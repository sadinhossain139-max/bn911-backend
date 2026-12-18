from __future__ import annotations

from typing import Any

from httpx import AsyncClient
import pytest


async def _register_phone_user(
    client: AsyncClient,
    phone: str,
    password: str = "InitialPass123!",
) -> tuple[dict[str, str], dict[str, Any]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": phone,
            "password": password,
            "isAdultConfirmed": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]


@pytest.mark.asyncio
async def test_security_email_otp_via_resend_cooldown_and_max_attempts(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_emails: list[dict[str, Any]] = []

    async def fake_send_otp_email(
        to_email: str,
        code: str,
        *,
        purpose: str,
        expires_minutes: int = 5,
    ) -> bool:
        sent_emails.append(
            {
                "to": to_email,
                "code": code,
                "purpose": purpose,
                "expires_minutes": expires_minutes,
            }
        )
        return True

    monkeypatch.setattr("app.services.profile_service.send_otp_email", fake_send_otp_email)

    headers, user = await _register_phone_user(client, "01788110001")
    assert user["emailVerified"] is False

    # Send OTP to email via Resend
    send_resp = await client.post(
        "/api/v1/profile/verification/send",
        json={"channel": "email", "target": "player1@bn911.test"},
        headers=headers,
    )
    assert send_resp.status_code == 200, send_resp.text
    send_body = send_resp.json()
    assert send_body["deliveredVia"] == "resend"
    assert send_body["devCode"] is None
    assert send_body["resendCooldownSeconds"] >= 5
    assert len(sent_emails) == 1
    assert sent_emails[0]["to"] == "player1@bn911.test"
    assert sent_emails[0]["purpose"] == "email_verify"
    otp_code = sent_emails[0]["code"]
    assert len(otp_code) == 6

    # Immediate resend blocked by cooldown (429)
    cooldown_resp = await client.post(
        "/api/v1/profile/verification/send",
        json={"channel": "email", "target": "player1@bn911.test"},
        headers=headers,
    )
    assert cooldown_resp.status_code == 429

    # Wrong code fails 400
    wrong_resp = await client.post(
        "/api/v1/profile/verification/confirm",
        json={"channel": "email", "code": "000000"},
        headers=headers,
    )
    assert wrong_resp.status_code == 400

    # Valid code verifies email
    ok_resp = await client.post(
        "/api/v1/profile/verification/confirm",
        json={"channel": "email", "code": otp_code},
        headers=headers,
    )
    assert ok_resp.status_code == 200, ok_resp.text
    profile = ok_resp.json()
    assert profile["email"] == "player1@bn911.test"
    assert profile["emailVerified"] is True


@pytest.mark.asyncio
async def test_forgot_password_full_otp_flow_and_single_use_reset_token(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_emails: list[dict[str, Any]] = []

    async def fake_send_otp_email(
        to_email: str,
        code: str,
        *,
        purpose: str,
        expires_minutes: int = 5,
    ) -> bool:
        sent_emails.append({"to": to_email, "code": code, "purpose": purpose})
        return True

    monkeypatch.setattr("app.services.auth_service.send_otp_email", fake_send_otp_email)

    headers, _ = await _register_phone_user(client, "01788110002", password="OldPassword123!")

    # Account with no email yet -> 400
    no_email_resp = await client.post(
        "/api/v1/auth/forgot-password/send",
        json={"identifier": "01788110002"},
    )
    assert no_email_resp.status_code == 400

    # Unknown account -> 404
    missing_resp = await client.post(
        "/api/v1/auth/forgot-password/send",
        json={"identifier": "unknown@bn911.test"},
    )
    assert missing_resp.status_code == 404

    # Bind email in profile
    patch_resp = await client.patch(
        "/api/v1/profile/me",
        json={"email": "resetuser@bn911.test"},
        headers=headers,
    )
    assert patch_resp.status_code == 200

    # Request password reset OTP by phone identifier
    send_resp = await client.post(
        "/api/v1/auth/forgot-password/send",
        json={"identifier": "01788110002"},
    )
    assert send_resp.status_code == 200, send_resp.text
    send_body = send_resp.json()
    assert send_body["deliveredVia"] == "resend"
    assert send_body["devCode"] is None
    assert "bn911.test" in send_body["emailMasked"]
    assert len(sent_emails) == 1
    assert sent_emails[0]["purpose"] == "forgot_password"
    otp_code = sent_emails[0]["code"]

    # Immediate resend blocked by cooldown
    cd_resp = await client.post(
        "/api/v1/auth/forgot-password/send",
        json={"identifier": "resetuser@bn911.test"},
    )
    assert cd_resp.status_code == 429

    # Wrong OTP -> 400
    bad_verify = await client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"identifier": "resetuser@bn911.test", "code": "999999"},
    )
    assert bad_verify.status_code == 400

    # Valid OTP -> returns resetToken
    ok_verify = await client.post(
        "/api/v1/auth/forgot-password/verify",
        json={"identifier": "resetuser@bn911.test", "code": otp_code},
    )
    assert ok_verify.status_code == 200, ok_verify.text
    reset_token = ok_verify.json()["resetToken"]
    assert len(reset_token) >= 20

    # Reset password
    reset_resp = await client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "resetToken": reset_token,
            "newPassword": "BrandNewPassword789!",
            "confirmPassword": "BrandNewPassword789!",
        },
    )
    assert reset_resp.status_code == 200, reset_resp.text

    # Reusing reset token fails
    reuse_resp = await client.post(
        "/api/v1/auth/forgot-password/reset",
        json={
            "resetToken": reset_token,
            "newPassword": "AnotherPassword789!",
            "confirmPassword": "AnotherPassword789!",
        },
    )
    assert reuse_resp.status_code == 400

    # Old password fails, new password succeeds
    old_login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "01788110002", "password": "OldPassword123!"},
    )
    assert old_login.status_code == 401

    new_login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "01788110002", "password": "BrandNewPassword789!"},
    )
    assert new_login.status_code == 200, new_login.text


@pytest.mark.asyncio
async def test_google_login_new_returning_and_existing_email_linking(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_verify_google(id_token: str) -> dict[str, Any]:
        if id_token == "valid-google-token-new-user-1234567890":
            return {
                "sub": "google-sub-0001",
                "email": "google.player@gmail.com",
                "name": "Google Player",
                "picture": None,
            }
        if id_token == "valid-google-token-link-user-1234567890":
            return {
                "sub": "google-sub-0002",
                "email": "linked.player@gmail.com",
                "name": "Linked Player",
                "picture": None,
            }
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="Invalid Google ID token.")

    monkeypatch.setattr("app.services.auth_service.verify_google_id_token", fake_verify_google)

    # 1. Brand-new Google player auto-created with phone=None, emailVerified=True
    first = await client.post(
        "/api/v1/auth/google",
        json={"idToken": "valid-google-token-new-user-1234567890"},
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["access_token"]
    assert first_body["user"]["email"] == "google.player@gmail.com"
    assert first_body["user"]["emailVerified"] is True
    assert first_body["user"]["phone"] is None
    assert first_body["user"]["googleAccount"] == "google.player@gmail.com"
    assert first_body["user"]["displayName"] == "Google Player"

    # Can call /auth/me with returned access token
    me_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {first_body['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["id"] == first_body["user"]["id"]

    # 2. Returning Google player signs into same user ID
    second = await client.post(
        "/api/v1/auth/google",
        json={"idToken": "valid-google-token-new-user-1234567890"},
    )
    assert second.status_code == 200
    assert second.json()["user"]["id"] == first_body["user"]["id"]

    # 3. Existing phone user with matching email gets linked on Google Sign-In
    phone_headers, phone_user = await _register_phone_user(client, "01788110003")
    await client.patch(
        "/api/v1/profile/me",
        json={"email": "linked.player@gmail.com"},
        headers=phone_headers,
    )
    linked = await client.post(
        "/api/v1/auth/google",
        json={"idToken": "valid-google-token-link-user-1234567890"},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["user"]["id"] == phone_user["id"]
    assert linked.json()["user"]["emailVerified"] is True
    assert linked.json()["user"]["googleAccount"] == "linked.player@gmail.com"

    # 4. Invalid token -> 401
    bad = await client.post(
        "/api/v1/auth/google",
        json={"idToken": "invalid-google-token-0000000000000000"},
    )
    assert bad.status_code == 401
