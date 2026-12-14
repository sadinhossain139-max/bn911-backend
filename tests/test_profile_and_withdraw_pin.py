from __future__ import annotations

from decimal import Decimal
import re
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient
from app.models import Notification
from app.services.wallet_service import (
    apply_game_credit,
    apply_game_debit,
    apply_game_rollback,
)


async def _register_player(
    client: AsyncClient,
    *,
    username: str,
    email: str,
    phone: str,
) -> tuple[uuid.UUID, dict[str, str], dict]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": email,
            "phone": phone,
            "password": "PlayerPassword123!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return (
        uuid.UUID(body["user"]["id"]),
        {"Authorization": f"Bearer {body['access_token']}"},
        body,
    )


@pytest.mark.asyncio
async def test_1_new_user_receives_8_digit_account_number_and_has_withdraw_password_false(
    client: AsyncClient,
) -> None:
    _, headers, reg_body = await _register_player(
        client,
        username="pin_user_one",
        email="pin1@example.com",
        phone="01781000001",
    )
    user = reg_body["user"]
    assert re.fullmatch(r"911\d{5}", user["accountNumber"])
    assert user["hasWithdrawPassword"] is False
    assert "withdrawPasswordHash" not in user
    assert "withdraw_password_hash" not in user
    assert "passwordHash" not in user
    assert "password_hash" not in user

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    me_body = me.json()
    assert me_body["accountNumber"] == user["accountNumber"]
    assert me_body["hasWithdrawPassword"] is False

    _, _, reg_body_2 = await _register_player(
        client,
        username="pin_user_two",
        email="pin2@example.com",
        phone="01781000002",
    )
    assert re.fullmatch(r"911\d{5}", reg_body_2["user"]["accountNumber"])
    assert reg_body_2["user"]["accountNumber"] != user["accountNumber"]


@pytest.mark.asyncio
async def test_2_withdraw_fails_with_not_set_code_before_pin_created(
    client: AsyncClient,
) -> None:
    _, headers, _ = await _register_player(
        client,
        username="no_pin_player",
        email="nopin@example.com",
        phone="01781000003",
    )

    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1500", "method": "bkash", "accountRef": "01781000003"},
        headers=headers,
    )
    assert dep.status_code == 201

    wdr = await client.post(
        "/api/v1/wallet/withdraw",
        json={"amountBDT": "500", "method": "bkash", "accountRef": "01781000003"},
        headers=headers,
    )
    assert wdr.status_code == 400
    assert "WITHDRAW_PASSWORD_NOT_SET" in wdr.json()["error"]["message"]


@pytest.mark.asyncio
async def test_3_set_and_change_withdraw_password_rules_and_notification(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers, _ = await _register_player(
        client,
        username="pin_changer",
        email="pinchanger@example.com",
        phone="01781000004",
    )

    # Mismatched confirmPassword rejected cleanly
    mismatch = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "456789", "confirmPassword": "999999"},
        headers=headers,
    )
    assert mismatch.status_code == 422

    # First-time setup succeeds without currentPassword
    first_set = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "456789", "confirmPassword": "456789"},
        headers=headers,
    )
    assert first_set.status_code == 200, first_set.text
    assert first_set.json() == {
        "hasWithdrawPassword": True,
        "message": "Withdrawal password saved successfully.",
    }

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["hasWithdrawPassword"] is True

    # Verify Bangla notification persisted
    async with db_session_factory() as session:
        notif = await session.scalar(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.title == "উত্তোলন পাসওয়ার্ড আপডেট হয়েছে",
            )
        )
        assert notif is not None
        assert notif.category.value == "system"

    # Changing existing password without currentPassword is rejected (400)
    missing_current = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "654321", "confirmPassword": "654321"},
        headers=headers,
    )
    assert missing_current.status_code == 400

    # Changing existing password with wrong currentPassword is rejected (400)
    wrong_current = await client.post(
        "/api/v1/profile/withdraw-password",
        json={
            "currentPassword": "000000",
            "newPassword": "654321",
            "confirmPassword": "654321",
        },
        headers=headers,
    )
    assert wrong_current.status_code == 400

    # Changing with valid currentPassword succeeds (200)
    valid_change = await client.post(
        "/api/v1/profile/withdraw-password",
        json={
            "currentPassword": "456789",
            "newPassword": "654321",
            "confirmPassword": "654321",
        },
        headers=headers,
    )
    assert valid_change.status_code == 200
    assert valid_change.json()["hasWithdrawPassword"] is True


@pytest.mark.asyncio
async def test_4_withdraw_rejects_wrong_password_and_succeeds_with_correct_password(
    client: AsyncClient,
) -> None:
    _, headers, _ = await _register_player(
        client,
        username="pin_withdraw_ok",
        email="pinwdr@example.com",
        phone="01781000005",
    )

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "3000", "method": "nagad", "accountRef": "01881000005"},
        headers=headers,
    )

    set_pin = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "Pin911!", "confirmPassword": "Pin911!"},
        headers=headers,
    )
    assert set_pin.status_code == 200

    missing_pw = await client.post(
        "/api/v1/wallet/withdraw",
        json={"amountBDT": "500", "method": "nagad", "accountRef": "01881000005"},
        headers=headers,
    )
    assert missing_pw.status_code == 400
    assert "Incorrect withdrawal password." in missing_pw.json()["error"]["message"]

    wrong_pw = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "500",
            "method": "nagad",
            "accountRef": "01881000005",
            "withdrawPassword": "wrong-pin",
        },
        headers=headers,
    )
    assert wrong_pw.status_code == 400
    assert "Incorrect withdrawal password." in wrong_pw.json()["error"]["message"]

    ok_camel = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "700",
            "method": "nagad",
            "accountRef": "01881000005",
            "withdrawPassword": "Pin911!",
        },
        headers=headers,
    )
    assert ok_camel.status_code == 201
    assert ok_camel.json()["balance"]["availableBDT"] == 2300.0

    ok_snake = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "600",
            "method": "bkash",
            "accountRef": "01781000005",
            "withdraw_password": "Pin911!",
        },
        headers=headers,
    )
    assert ok_snake.status_code == 201
    assert ok_snake.json()["balance"]["availableBDT"] == 1700.0


@pytest.mark.asyncio
async def test_5_patch_profile_updates_display_name_and_unique_email(
    client: AsyncClient,
) -> None:
    _, headers_a, _ = await _register_player(
        client,
        username="profile_alice",
        email="alice_orig@example.com",
        phone="01781000006",
    )
    _, _, _ = await _register_player(
        client,
        username="profile_bob",
        email="bob_taken@example.com",
        phone="01781000007",
    )

    # Empty body rejected cleanly
    empty_patch = await client.patch(
        "/api/v1/profile/me",
        json={},
        headers=headers_a,
    )
    assert empty_patch.status_code == 422

    # Duplicate email belonging to Bob returns 409 Conflict
    dup_email = await client.patch(
        "/api/v1/profile/me",
        json={"email": "BOB_TAKEN@example.com"},
        headers=headers_a,
    )
    assert dup_email.status_code == 409

    # Valid update mutates displayName and email and persists
    updated = await client.patch(
        "/api/v1/profile/me",
        json={"displayName": "Alice Rahman", "email": "Alice.New@example.com"},
        headers=headers_a,
    )
    assert updated.status_code == 200, updated.text
    u_body = updated.json()
    assert u_body["displayName"] == "Alice Rahman"
    assert u_body["email"] == "alice.new@example.com"

    me = await client.get("/api/v1/auth/me", headers=headers_a)
    assert me.status_code == 200
    assert me.json()["displayName"] == "Alice Rahman"
    assert me.json()["email"] == "alice.new@example.com"


@pytest.mark.asyncio
async def test_6_bet_history_paginates_filters_and_computes_bdt_totals(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers, _ = await _register_player(
        client,
        username="bet_history_player",
        email="bethist@example.com",
        phone="01781000008",
    )

    await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "123456", "confirmPassword": "123456"},
        headers=headers,
    )
    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "5000", "method": "bkash", "accountRef": "01781000008"},
        headers=headers,
    )
    await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "500",
            "method": "bkash",
            "accountRef": "01781000008",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )

    async with db_session_factory() as session:
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("200.00"),
            idempotency_key="hist-bet-1",
            provider_round_id="rnd-hist-1",
            game_slug="aviator",
        )
        await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("450.50"),
            idempotency_key="hist-win-1",
            provider_round_id="rnd-hist-1",
            game_slug="aviator",
        )
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("100.00"),
            idempotency_key="hist-bet-2",
            provider_round_id="rnd-hist-2",
            game_slug="super-ace",
        )
        await apply_game_rollback(
            session,
            test_redis,
            user_id=user_id,
            original_idempotency_key="hist-bet-2",
            rollback_idempotency_key="hist-rbk-2",
        )

    # All gaming types (2 bets + 1 win + 1 rollback = 4 items; excludes deposit/withdraw)
    res_p1 = await client.get(
        "/api/v1/profile/bet-history?page=1&pageSize=2&type=all",
        headers=headers,
    )
    assert res_p1.status_code == 200, res_p1.text
    p1 = res_p1.json()
    assert p1["total"] == 4
    assert p1["page"] == 1
    assert p1["pageSize"] == 2
    assert p1["totalPages"] == 2
    assert len(p1["items"]) == 2
    assert p1["totalBetsCount"] == 2
    assert p1["totalWageredBDT"] == 300.0
    assert p1["totalWonBDT"] == 450.5

    for item in p1["items"]:
        assert item["type"] in {"bet", "win", "rollback"}
        assert "gameSlug" in item
        assert "amountBDT" in item
        assert "providerRoundId" in item
        assert "createdAt" in item

    # Filter type=win preserves overall user summary totals
    only_wins = await client.get(
        "/api/v1/profile/bet-history?type=win",
        headers=headers,
    )
    assert only_wins.status_code == 200
    w_body = only_wins.json()
    assert w_body["total"] == 1
    assert w_body["items"][0]["type"] == "win"
    assert w_body["items"][0]["gameSlug"] == "aviator"
    assert w_body["items"][0]["amountBDT"] == 450.5
    assert w_body["items"][0]["providerRoundId"] == "rnd-hist-1"
    assert w_body["totalBetsCount"] == 2
    assert w_body["totalWageredBDT"] == 300.0
    assert w_body["totalWonBDT"] == 450.5

    # Invalid type filter rejected cleanly
    bad_filter = await client.get(
        "/api/v1/profile/bet-history?type=deposit",
        headers=headers,
    )
    assert bad_filter.status_code == 422
