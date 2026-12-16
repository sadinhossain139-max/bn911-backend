from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient
from app.models import (
    DailyCheckIn,
    PaymentMethod,
    Transaction,
    TransactionStatus,
    TransactionType,
    Wallet,
)
from app.services.checkin_service import BD_TZ
from app.services.wallet_service import apply_game_debit


async def _register_player(client: AsyncClient, phone: str) -> tuple[uuid.UUID, dict[str, str]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "phone": phone,
            "password": "CheckInPassword123!",
            "isAdultConfirmed": True,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return uuid.UUID(body["user"]["id"]), {
        "Authorization": f"Bearer {body['access_token']}"
    }


async def _seed_deposit_tx(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    amount_bdt: Decimal,
    *,
    status: TransactionStatus = TransactionStatus.COMPLETED,
    created_at: datetime | None = None,
) -> None:
    async with session_factory() as session:
        wallet = await session.scalar(select(Wallet).where(Wallet.user_id == user_id))
        assert wallet is not None
        before = Decimal(wallet.available_bdt)
        after = before + amount_bdt if status == TransactionStatus.COMPLETED else before
        wallet.available_bdt = after
        tx = Transaction(
            id=uuid.uuid4(),
            user_id=user_id,
            type=TransactionType.DEPOSIT,
            method=PaymentMethod.BKASH,
            amount_bdt=amount_bdt,
            balance_before_bdt=before,
            balance_after_bdt=after,
            status=status,
            reference=f"BN-DEP-{uuid.uuid4().hex[:8].upper()}",
            sender_account="01711000111",
            created_at=created_at or datetime.now(timezone.utc),
        )
        session.add(tx)
        await session.commit()


@pytest.mark.asyncio
async def test_1_zero_deposit_is_blocked_from_checkin(client: AsyncClient) -> None:
    _, headers = await _register_player(client, "01711110001")

    status_res = await client.get("/api/v1/rewards/checkin", headers=headers)
    assert status_res.status_code == 200, status_res.text
    status_body = status_res.json()
    assert status_body["currentStreak"] == 0
    assert status_body["nextDay"] == 1
    assert status_body["checkedInToday"] is False
    assert status_body["canCheckInToday"] is False
    assert status_body["requiredDepositBDT"] == 100.0
    assert status_body["depositRemainingBDT"] == 100.0
    assert status_body["blockingReason"]
    assert status_body["days"][0]["status"] == "incomplete"
    assert status_body["days"][1]["status"] == "locked"

    claim_res = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert claim_res.status_code == 400
    assert "৳100" in claim_res.json()["error"]["message"]


@pytest.mark.asyncio
async def test_2_partial_50_bdt_deposit_and_pending_deposit_still_blocked(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_player(client, "01711110002")

    # 50 BDT completed + 200 BDT pending (pending must NOT count)
    await _seed_deposit_tx(db_session_factory, user_id, Decimal("50.00"))
    await _seed_deposit_tx(
        db_session_factory,
        user_id,
        Decimal("200.00"),
        status=TransactionStatus.PENDING,
    )

    status_res = await client.get("/api/v1/rewards/checkin", headers=headers)
    assert status_res.status_code == 200
    body = status_res.json()
    assert body["todayDepositBDT"] == 50.0
    assert body["depositRemainingBDT"] == 50.0
    assert body["canCheckInToday"] is False

    claim_res = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert claim_res.status_code == 400


@pytest.mark.asyncio
async def test_3_100_bdt_deposit_unlocks_day1_and_prevents_double_claim(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_player(client, "01711110003")
    await _seed_deposit_tx(db_session_factory, user_id, Decimal("100.00"))

    status_res = await client.get("/api/v1/rewards/checkin", headers=headers)
    assert status_res.status_code == 200
    status_body = status_res.json()
    assert status_body["canCheckInToday"] is True
    assert status_body["blockingReason"] is None
    assert status_body["days"][0]["status"] == "claimable"

    claim_res = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert claim_res.status_code == 200, claim_res.text
    claim_body = claim_res.json()
    assert claim_body["claimedDay"] == 1
    assert claim_body["rewardBDT"] == 5.0
    assert claim_body["balance"]["availableBDT"] == 105.0
    assert claim_body["status"]["checkedInToday"] is True
    assert claim_body["status"]["currentStreak"] == 1
    assert claim_body["status"]["days"][0]["status"] == "claimed"

    # Bonus transaction recorded cleanly
    async with db_session_factory() as session:
        bonus_tx = await session.scalar(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.type == TransactionType.BONUS,
            )
        )
        assert bonus_tx is not None
        assert bonus_tx.amount_bdt == Decimal("5.00")

    # Duplicate claim on same day rejected with 409
    dup_res = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert dup_res.status_code == 409


@pytest.mark.asyncio
async def test_4_day2_requires_deposit_and_wager_after_yesterday_day1(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_player(client, "01711110004")

    yesterday_bd = datetime.now(timezone.utc).astimezone(BD_TZ).date() - timedelta(days=1)
    async with db_session_factory() as session:
        session.add(
            DailyCheckIn(
                user_id=user_id,
                checkin_date=yesterday_bd,
                streak_day=1,
                reward_bdt=Decimal("5.00"),
                deposit_bdt_at_claim=Decimal("100.00"),
                wager_bdt_at_claim=Decimal("0.00"),
            )
        )
        await session.commit()

    # Deposit 200 BDT today via live wallet deposit endpoint (exceeds Day 2 150 BDT min)
    dep_res = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "200.00", "method": "bkash", "accountRef": "01711110004"},
        headers={**headers, "Idempotency-Key": "chk-dep-day2"},
    )
    assert dep_res.status_code == 201, dep_res.text

    # Before wager, Day 2 must still be blocked by 200 BDT wager requirement
    before_wager = await client.get("/api/v1/rewards/checkin", headers=headers)
    assert before_wager.status_code == 200
    bw_body = before_wager.json()
    assert bw_body["currentStreak"] == 1
    assert bw_body["nextDay"] == 2
    assert bw_body["requiredDepositBDT"] == 150.0
    assert bw_body["requiredWagerBDT"] == 200.0
    assert bw_body["depositRemainingBDT"] == 0.0
    assert bw_body["wagerRemainingBDT"] == 200.0
    assert bw_body["canCheckInToday"] is False
    assert bw_body["days"][0]["status"] == "claimed"
    assert bw_body["days"][1]["status"] == "incomplete"

    fail_claim = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert fail_claim.status_code == 400
    assert "৳200" in fail_claim.json()["error"]["message"]

    # Record 200 BDT wager cleanly
    async with db_session_factory() as session:
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("200.00"),
            idempotency_key="chk-bet-day2",
            provider_round_id="round-day2-001",
            game_slug="super-ace",
        )

    # Now Day 2 claim succeeds and awards +10 BDT (200 - 200 + 10 = 10 BDT)
    claim_res = await client.post("/api/v1/rewards/checkin", headers=headers)
    assert claim_res.status_code == 200, claim_res.text
    claim_body = claim_res.json()
    assert claim_body["claimedDay"] == 2
    assert claim_body["rewardBDT"] == 10.0
    assert claim_body["balance"]["availableBDT"] == 10.0
    assert claim_body["status"]["currentStreak"] == 2
    assert claim_body["status"]["days"][1]["status"] == "claimed"


@pytest.mark.asyncio
async def test_5_missed_day_resets_streak_to_day1(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_player(client, "01711110005")

    two_days_ago_bd = datetime.now(timezone.utc).astimezone(BD_TZ).date() - timedelta(days=2)
    async with db_session_factory() as session:
        session.add(
            DailyCheckIn(
                user_id=user_id,
                checkin_date=two_days_ago_bd,
                streak_day=3,
                reward_bdt=Decimal("20.00"),
                deposit_bdt_at_claim=Decimal("200.00"),
                wager_bdt_at_claim=Decimal("400.00"),
            )
        )
        await session.commit()

    status_res = await client.get("/api/v1/rewards/checkin", headers=headers)
    assert status_res.status_code == 200
    body = status_res.json()
    assert body["currentStreak"] == 0
    assert body["nextDay"] == 1
    assert body["streakResetNotice"] is True
    assert body["requiredDepositBDT"] == 100.0
    assert body["days"][0]["status"] == "incomplete"
