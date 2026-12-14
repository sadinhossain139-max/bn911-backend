from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

from fastapi import HTTPException
from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient, RedisKeys
from app.models import ResponsibleGamingSetting, Transaction, User, Wallet
from app.services.wallet_service import (
    InsufficientFundsError,
    apply_game_credit,
    apply_game_debit,
    apply_game_rollback,
)


async def _register_and_auth(client: AsyncClient) -> tuple[uuid.UUID, dict[str, str]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": "wallet_player",
            "email": "wallet@example.com",
            "phone": "01799887766",
            "password": "WalletPassword123!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return uuid.UUID(body["user"]["id"]), {
        "Authorization": f"Bearer {body['access_token']}"
    }


@pytest.mark.asyncio
async def test_1_get_balance_returns_bdt_zero_and_caches_in_redis(
    client: AsyncClient,
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)

    res = await client.get("/api/v1/wallet/balance", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["currency"] == "BDT"
    assert body["availableBDT"] == 0.0
    assert body["bonusBDT"] == 0.0
    assert body["lockedBDT"] == 0.0
    assert body["lastSyncedAt"]

    cached = await test_redis.get_json(RedisKeys.balance(str(user_id)))
    assert cached is not None
    assert cached["currency"] == "BDT"
    assert cached["availableBDT"] == 0.0


@pytest.mark.asyncio
async def test_2_deposit_credits_balance_updates_cache_and_enforces_idempotency(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)
    dep_headers = {**headers, "Idempotency-Key": "dep-key-001"}

    first = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2500.50", "method": "bkash", "accountRef": "01799887766"},
        headers=dep_headers,
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["balance"]["availableBDT"] == 2500.50
    assert first_body["transaction"]["type"] == "deposit"
    assert first_body["transaction"]["status"] == "completed"
    assert first_body["transaction"]["reference"].startswith("BN-DEP-")

    # Replay with identical Idempotency-Key must NOT double-credit
    replay = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2500.50", "method": "bkash", "accountRef": "01799887766"},
        headers=dep_headers,
    )
    assert replay.status_code == 201
    assert replay.json()["transaction"]["id"] == first_body["transaction"]["id"]
    assert replay.json()["balance"]["availableBDT"] == 2500.50

    async with db_session_factory() as session:
        tx = await session.scalar(
            select(Transaction).where(Transaction.idempotency_key == "dep-key-001")
        )
        assert tx is not None
        assert tx.balance_before_bdt == Decimal("0.00")
        assert tx.balance_after_bdt == Decimal("2500.50")

    cached = await test_redis.get_json(RedisKeys.balance(str(user_id)))
    assert cached["availableBDT"] == 2500.50


@pytest.mark.asyncio
async def test_3_deposit_enforces_min_daily_limit_and_self_exclusion(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_and_auth(client)

    too_small = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "100", "method": "nagad", "accountRef": "01811223344"},
        headers=headers,
    )
    assert too_small.status_code == 422

    async with db_session_factory() as session:
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_id
            )
        )
        assert rg is not None
        rg.daily_deposit_limit_bdt = Decimal("3000.00")
        await session.commit()

    ok_dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )
    assert ok_dep.status_code == 201

    over_limit = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1500", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )
    assert over_limit.status_code == 400
    assert "daily deposit limit" in over_limit.json()["error"]["message"].lower()

    # Self-exclusion blocks deposit with 403
    async with db_session_factory() as session:
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_id
            )
        )
        assert rg is not None
        rg.self_excluded_until = datetime.now(timezone.utc) + timedelta(days=180)
        await session.commit()

    blocked = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "500", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )
    assert blocked.status_code == 403


@pytest.mark.asyncio
async def test_4_withdraw_deducts_available_rejects_shortfall_and_never_uses_bonus(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_and_auth(client)

    pin_res = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "123456", "confirmPassword": "123456"},
        headers=headers,
    )
    assert pin_res.status_code == 200

    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )
    assert dep.status_code == 201

    # Add 5,000 bonus BDT directly — must NEVER be withdrawable
    async with db_session_factory() as session:
        wallet = await session.scalar(select(Wallet).where(Wallet.user_id == user_id))
        assert wallet is not None
        wallet.bonus_bdt = Decimal("5000.00")
        await session.commit()

    too_much = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "1500",
            "method": "nagad",
            "accountRef": "01811223344",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )
    assert too_much.status_code == 400
    assert "insufficient" in too_much.json()["error"]["message"].lower()

    ok_wdr = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "600",
            "method": "nagad",
            "accountRef": "01811223344",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )
    assert ok_wdr.status_code == 201
    body = ok_wdr.json()
    assert body["transaction"]["type"] == "withdraw"
    assert body["transaction"]["status"] == "pending"
    assert body["balance"]["availableBDT"] == 400.0
    assert body["balance"]["bonusBDT"] == 5000.0


@pytest.mark.asyncio
async def test_5_withdraw_allowed_during_cooling_off_and_self_exclusion(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_and_auth(client)

    pin_res = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "123456", "confirmPassword": "123456"},
        headers=headers,
    )
    assert pin_res.status_code == 200

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )

    async with db_session_factory() as session:
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_id
            )
        )
        assert rg is not None
        rg.cooling_off_until = datetime.now(timezone.utc) + timedelta(days=7)
        rg.self_excluded_until = datetime.now(timezone.utc) + timedelta(days=180)
        await session.commit()

    wdr = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "1000",
            "method": "nagad",
            "accountRef": "01911223344",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )
    assert wdr.status_code == 201
    assert wdr.json()["balance"]["availableBDT"] == 1000.0


@pytest.mark.asyncio
async def test_6_transactions_filter_and_pagination(client: AsyncClient) -> None:
    _, headers = await _register_and_auth(client)

    pin_res = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "123456", "confirmPassword": "123456"},
        headers=headers,
    )
    assert pin_res.status_code == 200

    for idx in range(3):
        await client.post(
            "/api/v1/wallet/deposit",
            json={"amountBDT": "1000", "method": "bkash", "accountRef": f"0171122334{idx}"},
            headers=headers,
        )
    await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "500",
            "method": "nagad",
            "accountRef": "01811223344",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )

    page1 = await client.get(
        "/api/v1/wallet/transactions?page=1&pageSize=2",
        headers=headers,
    )
    assert page1.status_code == 200
    p1_body = page1.json()
    assert p1_body["total"] == 4
    assert p1_body["page"] == 1
    assert p1_body["pageSize"] == 2
    assert p1_body["totalPages"] == 2
    assert len(p1_body["items"]) == 2

    only_pending_wdr = await client.get(
        "/api/v1/wallet/transactions?type=withdraw&status=pending",
        headers=headers,
    )
    assert only_pending_wdr.status_code == 200
    w_body = only_pending_wdr.json()
    assert w_body["total"] == 1
    assert w_body["items"][0]["type"] == "withdraw"
    assert w_body["items"][0]["status"] == "pending"


@pytest.mark.asyncio
async def test_7_apply_game_debit_idempotency_wager_tracking_and_insufficient_funds(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)
    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )

    async with db_session_factory() as session:
        res1 = await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("400.00"),
            idempotency_key="sa-bet-001",
            provider_round_id="rnd-100",
            game_slug="super-ace",
        )
        assert res1.balance.available_bdt == 600.0
        assert res1.transaction.type.value == "bet"

        # Retry same idempotency_key -> no double debit
        res2 = await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("400.00"),
            idempotency_key="sa-bet-001",
            provider_round_id="rnd-100",
            game_slug="super-ace",
        )
        assert res2.transaction.id == res1.transaction.id
        assert res2.balance.available_bdt == 600.0

        user = await session.scalar(select(User).where(User.id == user_id))
        assert user is not None
        assert user.total_wagered_bdt == Decimal("400.00")

        # Insufficient funds raises InsufficientFundsError
        with pytest.raises(InsufficientFundsError):
            await apply_game_debit(
                session,
                test_redis,
                user_id=user_id,
                amount_bdt=Decimal("900.00"),
                idempotency_key="sa-bet-002",
                provider_round_id="rnd-101",
                game_slug="super-ace",
            )


@pytest.mark.asyncio
async def test_8_apply_game_credit_idempotent_and_allows_zero_settlement(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, _ = await _register_and_auth(client)

    async with db_session_factory() as session:
        zero_res = await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("0.00"),
            idempotency_key="sa-win-zero",
            provider_round_id="rnd-200",
            game_slug="aviator",
        )
        assert zero_res.balance.available_bdt == 0.0

        win_res = await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("1250.75"),
            idempotency_key="sa-win-001",
            provider_round_id="rnd-201",
            game_slug="aviator",
        )
        assert win_res.balance.available_bdt == 1250.75

        # Idempotent replay
        win_replay = await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("1250.75"),
            idempotency_key="sa-win-001",
            provider_round_id="rnd-201",
            game_slug="aviator",
        )
        assert win_replay.transaction.id == win_res.transaction.id
        assert win_replay.balance.available_bdt == 1250.75


@pytest.mark.asyncio
async def test_9_apply_game_rollback_refunds_idempotently_and_handles_missing_bet(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)
    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )

    async with db_session_factory() as session:
        # Rollback for a bet that never arrived -> safe no-op, no phantom credit
        missing_tx, bal = await apply_game_rollback(
            session,
            test_redis,
            user_id=user_id,
            original_idempotency_key="nonexistent-bet",
            rollback_idempotency_key="rbk-missing-001",
        )
        assert missing_tx is None
        assert bal.available_bdt == 1000.0

        # Real bet then rollback
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("300.00"),
            idempotency_key="sa-bet-rbk",
            provider_round_id="rnd-300",
            game_slug="fortune-gems",
        )

        rbk_tx, bal_after = await apply_game_rollback(
            session,
            test_redis,
            user_id=user_id,
            original_idempotency_key="sa-bet-rbk",
            rollback_idempotency_key="rbk-key-001",
        )
        assert rbk_tx is not None
        assert rbk_tx.type.value == "rollback"
        assert bal_after.available_bdt == 1000.0

        # Replay rollback -> no double refund
        rbk_replay, bal_replay = await apply_game_rollback(
            session,
            test_redis,
            user_id=user_id,
            original_idempotency_key="sa-bet-rbk",
            rollback_idempotency_key="rbk-key-001",
        )
        assert rbk_replay is not None
        assert rbk_replay.id == rbk_tx.id
        assert bal_replay.available_bdt == 1000.0


@pytest.mark.asyncio
async def test_10_apply_game_debit_enforces_daily_wager_limit_and_self_exclusion(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)
    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "5000", "method": "bkash", "accountRef": "01711223344"},
        headers=headers,
    )

    async with db_session_factory() as session:
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_id
            )
        )
        assert rg is not None
        rg.daily_wager_limit_bdt = Decimal("1000.00")
        await session.commit()

        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("700.00"),
            idempotency_key="sa-wager-1",
            provider_round_id="rnd-400",
            game_slug="super-ace",
        )

        with pytest.raises(HTTPException) as exc_info:
            await apply_game_debit(
                session,
                test_redis,
                user_id=user_id,
                amount_bdt=Decimal("500.00"),
                idempotency_key="sa-wager-2",
                provider_round_id="rnd-401",
                game_slug="super-ace",
            )
        assert exc_info.value.status_code == 400

        rg.self_excluded_until = datetime.now(timezone.utc) + timedelta(days=180)
        await session.commit()

        with pytest.raises(HTTPException) as exc_se:
            await apply_game_debit(
                session,
                test_redis,
                user_id=user_id,
                amount_bdt=Decimal("100.00"),
                idempotency_key="sa-wager-3",
                provider_round_id="rnd-402",
                game_slug="super-ace",
            )
        assert exc_se.value.status_code == 403
