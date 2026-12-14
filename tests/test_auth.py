from __future__ import annotations

import base64
from decimal import Decimal
import re
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.models import ResponsibleGamingSetting, Wallet
from app.services.captcha_service import CAPTCHA_ERROR_MESSAGE_BN


def _valid_register_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "username": "tanvir_bd911",
        "email": "Tanvir@Example.com",
        "phone": "01712345678",
        "password": "StrongPassword123!",
        "is_age_verified": True,
        "accepted_terms": True,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_register_provisions_user_wallet_and_rg_atomically(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    resp = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    assert resp.status_code == 201, resp.text
    body = resp.json()

    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["expires_in"] > 0

    user_json = body["user"]
    expected_keys = {
        "id",
        "username",
        "displayName",
        "email",
        "phone",
        "vipTier",
        "vipProgressPercent",
        "totalWageredBDT",
        "kycStatus",
        "isAgeVerified",
        "joinedAt",
    }
    assert expected_keys.issubset(user_json.keys())
    assert user_json["username"] == "tanvir_bd911"
    assert user_json["email"] == "tanvir@example.com"
    assert user_json["phone"] == "+8801712345678"
    assert user_json["vipTier"] == "Bronze"
    assert user_json["vipProgressPercent"] == 0
    assert user_json["totalWageredBDT"] == 0.0
    assert user_json["kycStatus"] == "unverified"
    assert user_json["isAgeVerified"] is True

    user_uuid = uuid.UUID(user_json["id"])
    async with db_session_factory() as session:
        wallet = await session.scalar(select(Wallet).where(Wallet.user_id == user_uuid))
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_uuid
            )
        )
        assert wallet is not None
        assert wallet.currency == "BDT"
        assert wallet.available_bdt == Decimal("0.00")
        assert wallet.bonus_bdt == Decimal("0.00")
        assert wallet.locked_bdt == Decimal("0.00")

        assert rg is not None
        assert rg.session_reminder_minutes == 60
        assert rg.daily_deposit_limit_bdt is None
        assert rg.self_excluded_until is None


@pytest.mark.asyncio
async def test_register_rejects_underage(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/auth/register",
        json=_valid_register_payload(is_age_verified=False),
    )
    assert resp.status_code in (400, 422)


@pytest.mark.asyncio
async def test_register_duplicate_username_email_phone_returns_409(
    client: AsyncClient,
) -> None:
    first = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    assert first.status_code == 201

    dup_user = await client.post(
        "/api/v1/auth/register",
        json=_valid_register_payload(
            username="TANVIR_BD911",
            email="other1@example.com",
            phone="01812345678",
        ),
    )
    assert dup_user.status_code == 409

    dup_email = await client.post(
        "/api/v1/auth/register",
        json=_valid_register_payload(
            username="other_user2",
            email="tanvir@example.com",
            phone="01912345678",
        ),
    )
    assert dup_email.status_code == 409

    dup_phone = await client.post(
        "/api/v1/auth/register",
        json=_valid_register_payload(
            username="other_user3",
            email="other3@example.com",
            phone="+8801712345678",
        ),
    )
    assert dup_phone.status_code == 409


@pytest.mark.asyncio
async def test_login_succeeds_via_username_email_and_bd_phone(
    client: AsyncClient,
) -> None:
    reg = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    assert reg.status_code == 201

    for identifier in [
        "tanvir_bd911",
        "TANVIR@example.com",
        "01712345678",
        "+8801712345678",
    ]:
        res = await client.post(
            "/api/v1/auth/login",
            json={"identifier": identifier, "password": "StrongPassword123!"},
        )
        assert res.status_code == 200, f"Failed for {identifier}: {res.text}"
        assert res.json()["user"]["username"] == "tanvir_bd911"


@pytest.mark.asyncio
async def test_login_wrong_password_401_and_rate_limit_429(
    client: AsyncClient,
) -> None:
    reg = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    assert reg.status_code == 201

    for _ in range(10):
        res = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "tanvir_bd911", "password": "WrongPassword!"},
        )
        assert res.status_code == 401

    blocked = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "tanvir_bd911", "password": "StrongPassword123!"},
    )
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_me_requires_valid_access_token(client: AsyncClient) -> None:
    unauth = await client.get("/api/v1/auth/me")
    assert unauth.status_code == 401

    reg = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    token = reg.json()["access_token"]

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me.status_code == 200
    assert me.json()["username"] == "tanvir_bd911"


@pytest.mark.asyncio
async def test_logout_revokes_access_token_in_redis(client: AsyncClient) -> None:
    reg = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    access_token = reg.json()["access_token"]
    refresh_token = reg.json()["refresh_token"]

    logout_res = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": refresh_token},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert logout_res.status_code == 200

    me_after = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_after.status_code == 401


@pytest.mark.asyncio
async def test_refresh_rotates_tokens_and_blocks_replay(client: AsyncClient) -> None:
    reg = await client.post("/api/v1/auth/register", json=_valid_register_payload())
    old_refresh = reg.json()["refresh_token"]

    rotated = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert rotated.status_code == 200
    new_access = rotated.json()["access_token"]
    new_refresh = rotated.json()["refresh_token"]
    assert new_refresh != old_refresh

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {new_access}"},
    )
    assert me.status_code == 200

    replay = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert replay.status_code == 401


@pytest.mark.asyncio
async def test_get_captcha_returns_svg_data_url_and_stores_code_in_redis(
    client: AsyncClient,
    test_redis: RedisClient,
) -> None:
    resp = await client.get("/api/v1/auth/captcha")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("cache-control") == "no-store"

    body = resp.json()
    assert set(body.keys()) == {"captchaId", "imageDataUrl", "expiresInSeconds"}
    assert body["expiresInSeconds"] == 300
    uuid.UUID(body["captchaId"])

    prefix = "data:image/svg+xml;base64,"
    assert body["imageDataUrl"].startswith(prefix)
    svg_markup = base64.b64decode(body["imageDataUrl"][len(prefix) :]).decode("utf-8")
    assert svg_markup.startswith("<svg")
    assert svg_markup.endswith("</svg>")
    assert "<text" in svg_markup

    stored_code = await test_redis.get_str(RedisKeys.captcha(body["captchaId"]))
    assert stored_code is not None
    assert re.fullmatch(r"[2-9]{4}", stored_code)


@pytest.mark.asyncio
async def test_phone_only_register_with_captcha_generates_account_number_and_username(
    client: AsyncClient,
    test_redis: RedisClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAPTCHA_ENABLED", "true")
    get_settings.cache_clear()

    cap1 = await client.get("/api/v1/auth/captcha")
    assert cap1.status_code == 200
    cap1_id = cap1.json()["captchaId"]
    cap1_code = await test_redis.get_str(RedisKeys.captcha(cap1_id))
    assert cap1_code is not None

    reg1 = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01755551111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap1_id,
            "captchaAnswer": cap1_code,
        },
    )
    assert reg1.status_code == 201, reg1.text
    body1 = reg1.json()
    assert body1["access_token"]
    assert body1["refresh_token"]

    user1 = body1["user"]
    assert user1["email"] is None
    assert user1["phone"] == "+8801755551111"
    assert re.fullmatch(r"911\d{5}", user1["accountNumber"])
    assert user1["username"] == f"BN{user1['accountNumber']}"
    assert user1["displayName"] == f"Player {user1['accountNumber'][-4:]}"

    user1_uuid = uuid.UUID(user1["id"])
    async with db_session_factory() as session:
        wallet = await session.scalar(select(Wallet).where(Wallet.user_id == user1_uuid))
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user1_uuid
            )
        )
        assert wallet is not None
        assert rg is not None

    # Second phone-only user without email must also succeed cleanly (no NULL unique conflict)
    cap2 = await client.get("/api/v1/auth/captcha")
    assert cap2.status_code == 200
    cap2_id = cap2.json()["captchaId"]
    cap2_code = await test_redis.get_str(RedisKeys.captcha(cap2_id))
    assert cap2_code is not None

    reg2 = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "+8801755552222",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap2_id,
            "captchaAnswer": cap2_code,
        },
    )
    assert reg2.status_code == 201, reg2.text
    user2 = reg2.json()["user"]
    assert user2["email"] is None
    assert user2["accountNumber"] != user1["accountNumber"]
    assert user2["username"] != user1["username"]


@pytest.mark.asyncio
async def test_register_rejects_missing_wrong_or_reused_captcha_and_enforces_production(
    client: AsyncClient,
    test_redis: RedisClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAPTCHA_ENABLED", "true")
    get_settings.cache_clear()

    # 1. Missing CAPTCHA fails with 400
    missing = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766661111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert missing.status_code == 400
    assert missing.json()["error"]["message"] == CAPTCHA_ERROR_MESSAGE_BN

    # 2. Wrong CAPTCHA fails with 400 and consumes the challenge immediately
    cap1 = await client.get("/api/v1/auth/captcha")
    cap1_id = cap1.json()["captchaId"]
    real_code_1 = await test_redis.get_str(RedisKeys.captcha(cap1_id))
    assert real_code_1 is not None
    wrong_code = "9999" if real_code_1 != "9999" else "2222"

    wrong = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766661111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap1_id,
            "captchaAnswer": wrong_code,
        },
    )
    assert wrong.status_code == 400
    assert wrong.json()["error"]["message"] == CAPTCHA_ERROR_MESSAGE_BN

    # Retrying the same captchaId even with the real answer must still fail
    retry_consumed = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766661111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap1_id,
            "captchaAnswer": real_code_1,
        },
    )
    assert retry_consumed.status_code == 400
    assert retry_consumed.json()["error"]["message"] == CAPTCHA_ERROR_MESSAGE_BN

    # 3. Single-use after successful registration
    cap2 = await client.get("/api/v1/auth/captcha")
    cap2_id = cap2.json()["captchaId"]
    real_code_2 = await test_redis.get_str(RedisKeys.captcha(cap2_id))
    assert real_code_2 is not None

    ok_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766661111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap2_id,
            "captchaAnswer": real_code_2,
        },
    )
    assert ok_reg.status_code == 201

    reused = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766662222",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
            "captchaId": cap2_id,
            "captchaAnswer": real_code_2,
        },
    )
    assert reused.status_code == 400
    assert reused.json()["error"]["message"] == CAPTCHA_ERROR_MESSAGE_BN

    # 4. APP_ENV=production strictly requires CAPTCHA even if CAPTCHA_ENABLED=false
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET_KEY", "super-secure-production-secret-key-64chars")
    monkeypatch.setenv("CAPTCHA_ENABLED", "false")
    get_settings.cache_clear()

    prod_missing = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01766663333",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert prod_missing.status_code == 400
    assert prod_missing.json()["error"]["message"] == CAPTCHA_ERROR_MESSAGE_BN


@pytest.mark.asyncio
async def test_register_rejects_mismatched_confirm_password_and_unconfirmed_adult(
    client: AsyncClient,
) -> None:
    mismatch = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01777771111",
            "password": "StrongPassword123!",
            "confirmPassword": "DifferentPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert mismatch.status_code == 422

    underage = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01777771111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": False,
        },
    )
    assert underage.status_code == 422


@pytest.mark.asyncio
async def test_login_phone_only_user_via_bd_formats_account_number_and_username(
    client: AsyncClient,
) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01788881111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert reg.status_code == 201, reg.text
    user_info = reg.json()["user"]

    for identifier in [
        "01788881111",
        "+8801788881111",
        "8801788881111",
        user_info["accountNumber"],
        user_info["username"],
    ]:
        res = await client.post(
            "/api/v1/auth/login",
            json={"identifier": identifier, "password": "StrongPassword123!"},
        )
        assert res.status_code == 200, f"Failed for {identifier}: {res.text}"
        assert res.json()["user"]["id"] == user_info["id"]

    # Rate limit must share the normalized phone bucket across 017... and +88017...
    for idx in range(10):
        ident = "01788881111" if idx < 5 else "+8801788881111"
        bad = await client.post(
            "/api/v1/auth/login",
            json={"identifier": ident, "password": "WrongPassword!"},
        )
        assert bad.status_code == 401

    blocked = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "+8801788881111", "password": "StrongPassword123!"},
    )
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_admin_bootstrap_phone_promotes_on_register_and_login(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ADMIN_BOOTSTRAP_PHONE", "01799990001")
    get_settings.cache_clear()

    owner = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "+8801799990001",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert owner.status_code == 201, owner.text
    assert owner.json()["user"]["isAdmin"] is True
    owner_headers = {"Authorization": f"Bearer {owner.json()['access_token']}"}
    admin_ok = await client.get("/api/v1/admin/overview", headers=owner_headers)
    assert admin_ok.status_code == 200

    # Normal player starts non-admin, then gets promoted on login once configured
    player = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01799990002",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert player.status_code == 201
    assert player.json()["user"]["isAdmin"] is False

    monkeypatch.setenv("ADMIN_BOOTSTRAP_PHONE", "+8801799990002")
    get_settings.cache_clear()

    promoted = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "01799990002", "password": "StrongPassword123!"},
    )
    assert promoted.status_code == 200
    assert promoted.json()["user"]["isAdmin"] is True
    promoted_headers = {"Authorization": f"Bearer {promoted.json()['access_token']}"}
    admin_after_login = await client.get("/api/v1/admin/overview", headers=promoted_headers)
    assert admin_after_login.status_code == 200


@pytest.mark.asyncio
async def test_phone_only_user_can_add_email_via_profile_patch(
    client: AsyncClient,
) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": "01744441111",
            "password": "StrongPassword123!",
            "confirmPassword": "StrongPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["user"]["email"] is None
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    patch = await client.patch(
        "/api/v1/profile/me",
        json={"email": "PlayerOne@Example.com"},
        headers=headers,
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()["email"] == "playerone@example.com"

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "playerone@example.com"
