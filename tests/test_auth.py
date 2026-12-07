from __future__ import annotations

from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import ResponsibleGamingSetting, Wallet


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
