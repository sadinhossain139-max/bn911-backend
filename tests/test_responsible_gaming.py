from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient
from app.core.seed import SEED_GAMES
from app.models import (
    Game,
    GameSession,
    GameSessionStatus,
    ResponsibleGamingSetting,
)
from app.services.wallet_service import apply_game_credit, apply_game_debit


async def _register_and_auth(client: AsyncClient) -> tuple[uuid.UUID, dict[str, str]]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "username": "rg_player_01",
            "email": "rg_player@example.com",
            "phone": "01755443322",
            "password": "SafePassword123!",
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
async def test_1_get_default_rg_settings(client: AsyncClient) -> None:
    _, headers = await _register_and_auth(client)

    res = await client.get("/api/v1/responsible-gaming", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["dailyDepositLimitBDT"] is None
    assert body["weeklyLossLimitBDT"] is None
    assert body["dailyWagerLimitBDT"] is None
    assert body["sessionReminderMinutes"] == 60
    assert body["coolingOffUntil"] is None
    assert body["selfExcludedUntil"] is None
    assert body["pendingLimitChanges"] == []
    assert body["isRestricted"] is False


@pytest.mark.asyncio
async def test_2_setting_initial_limit_and_lowering_apply_immediately(
    client: AsyncClient,
) -> None:
    _, headers = await _register_and_auth(client)

    set_res = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 5000},
        headers=headers,
    )
    assert set_res.status_code == 200
    assert set_res.json()["dailyDepositLimitBDT"] == 5000.0
    assert set_res.json()["pendingLimitChanges"] == []

    lower_res = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 2000},
        headers=headers,
    )
    assert lower_res.status_code == 200
    assert lower_res.json()["dailyDepositLimitBDT"] == 2000.0
    assert lower_res.json()["pendingLimitChanges"] == []


@pytest.mark.asyncio
async def test_3_increasing_or_removing_limit_queues_24h_and_enforces_old_limit(
    client: AsyncClient,
) -> None:
    _, headers = await _register_and_auth(client)

    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 2000},
        headers=headers,
    )

    inc_res = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 10000},
        headers=headers,
    )
    assert inc_res.status_code == 200
    inc_body = inc_res.json()
    assert inc_body["dailyDepositLimitBDT"] == 2000.0
    assert len(inc_body["pendingLimitChanges"]) == 1
    assert inc_body["pendingLimitChanges"][0]["field"] == "dailyDepositLimitBDT"
    assert inc_body["pendingLimitChanges"][0]["requestedValueBDT"] == 10000.0

    # Immediate deposit of 3,000 BDT must STILL be rejected under active 2,000 limit
    dep_fail = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "3000", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )
    assert dep_fail.status_code == 400

    # Requesting removal (null) also stays queued for 24h while keeping 2,000 active
    rm_res = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": None},
        headers=headers,
    )
    assert rm_res.status_code == 200
    assert rm_res.json()["dailyDepositLimitBDT"] == 2000.0
    assert rm_res.json()["pendingLimitChanges"][0]["requestedValueBDT"] is None


@pytest.mark.asyncio
async def test_4_matured_pending_limit_promotes_automatically_on_deposit(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id, headers = await _register_and_auth(client)

    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 2000},
        headers=headers,
    )
    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 10000},
        headers=headers,
    )

    # Simulate 24 hours elapsing by backdating effective_at in DB
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    async with db_session_factory() as session:
        rg = await session.scalar(
            select(ResponsibleGamingSetting).where(
                ResponsibleGamingSetting.user_id == user_id
            )
        )
        assert rg is not None
        rg.pending_limit_changes = {
            "dailyDepositLimitBDT": {
                "requested_value_bdt": "10000.00",
                "effective_at": past_iso,
            }
        }
        await session.commit()

    # Deposit of 3,000 BDT now succeeds because wallet_service auto-promotes matured limit
    dep_ok = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "3000", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )
    assert dep_ok.status_code == 201

    settings_after = await client.get("/api/v1/responsible-gaming", headers=headers)
    assert settings_after.status_code == 200
    assert settings_after.json()["dailyDepositLimitBDT"] == 10000.0
    assert settings_after.json()["pendingLimitChanges"] == []


@pytest.mark.asyncio
async def test_5_lowering_limit_cancels_pending_increase(client: AsyncClient) -> None:
    _, headers = await _register_and_auth(client)

    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 3000},
        headers=headers,
    )
    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 15000},
        headers=headers,
    )

    lower = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"dailyDepositLimitBDT": 1500},
        headers=headers,
    )
    assert lower.status_code == 200
    assert lower.json()["dailyDepositLimitBDT"] == 1500.0
    assert lower.json()["pendingLimitChanges"] == []


@pytest.mark.asyncio
async def test_6_cooling_off_blocks_deposits_and_forbids_shortening(
    client: AsyncClient,
) -> None:
    _, headers = await _register_and_auth(client)

    co_30 = await client.post(
        "/api/v1/responsible-gaming/cooling-off",
        json={"duration": "30d"},
        headers=headers,
    )
    assert co_30.status_code == 200
    assert co_30.json()["isRestricted"] is True
    assert co_30.json()["coolingOffUntil"] is not None

    # Deposits blocked (403)
    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "500", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )
    assert dep.status_code == 403

    # Attempting to shorten 30d -> 24h is rejected (400)
    shorten = await client.post(
        "/api/v1/responsible-gaming/cooling-off",
        json={"duration": "24h"},
        headers=headers,
    )
    assert shorten.status_code == 400


@pytest.mark.asyncio
async def test_7_self_exclusion_requires_confirm_closes_sessions_blocks_deposit_allows_withdraw(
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

    # Deposit cash before excluding so we can test withdrawal afterward
    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2000", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )
    assert dep.status_code == 201

    # Seed one game + active game session to confirm self-exclusion closes it
    async with db_session_factory() as session:
        game = Game(**SEED_GAMES[0])
        session.add(game)
        await session.flush()
        active_sess = GameSession(
            session_token="sess-active-rg-test",
            user_id=user_id,
            game_id=game.id,
            launch_url="/mock-frame/super-ace",
            status=GameSessionStatus.ACTIVE,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
        )
        session.add(active_sess)
        await session.commit()

    # Reject when confirmedConsequences=False
    rejected = await client.post(
        "/api/v1/responsible-gaming/self-exclude",
        json={"duration": "6m", "confirmedConsequences": False},
        headers=headers,
    )
    assert rejected.status_code == 422

    # Activate 6m self-exclusion
    excl = await client.post(
        "/api/v1/responsible-gaming/self-exclude",
        json={"duration": "6m", "confirmedConsequences": True},
        headers=headers,
    )
    assert excl.status_code == 200
    assert excl.json()["isRestricted"] is True
    assert excl.json()["selfExcludedUntil"] is not None

    # Active session is now CLOSED
    async with db_session_factory() as session:
        sess_row = await session.scalar(
            select(GameSession).where(
                GameSession.session_token == "sess-active-rg-test"
            )
        )
        assert sess_row is not None
        assert sess_row.status == GameSessionStatus.CLOSED

    # Deposits blocked (403)
    dep_blocked = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "500", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )
    assert dep_blocked.status_code == 403

    # Cash withdrawal still allowed (201)
    wdr = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "1000",
            "method": "nagad",
            "accountRef": "01855443322",
            "withdrawPassword": "123456",
        },
        headers=headers,
    )
    assert wdr.status_code == 201
    assert wdr.json()["balance"]["availableBDT"] == 1000.0


@pytest.mark.asyncio
async def test_8_rg_usage_tracks_deposits_wagers_and_weekly_net_loss(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_and_auth(client)

    await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={
            "dailyDepositLimitBDT": 10000,
            "dailyWagerLimitBDT": 5000,
            "weeklyLossLimitBDT": 3000,
        },
        headers=headers,
    )

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "4000", "method": "bkash", "accountRef": "01755443322"},
        headers=headers,
    )

    async with db_session_factory() as session:
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("1500.00"),
            idempotency_key="rg-usage-bet-1",
            provider_round_id="rnd-u1",
            game_slug="super-ace",
        )
        await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("500.00"),
            idempotency_key="rg-usage-win-1",
            provider_round_id="rnd-u1",
            game_slug="super-ace",
        )

    usage = await client.get("/api/v1/responsible-gaming/usage", headers=headers)
    assert usage.status_code == 200
    body = usage.json()
    assert body["todayDepositedBDT"] == 4000.0
    assert body["todayWageredBDT"] == 1500.0
    assert body["weeklyNetLossBDT"] == 1000.0
    assert body["remainingDailyDepositBDT"] == 6000.0
    assert body["remainingDailyWagerBDT"] == 3500.0
    assert body["remainingWeeklyLossBDT"] == 2000.0


@pytest.mark.asyncio
async def test_9_session_reminder_validates_allowed_intervals(
    client: AsyncClient,
) -> None:
    _, headers = await _register_and_auth(client)

    for valid in (30, 60, 90, 120):
        res = await client.patch(
            "/api/v1/responsible-gaming/limits",
            json={"sessionReminderMinutes": valid},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["sessionReminderMinutes"] == valid

    invalid = await client.patch(
        "/api/v1/responsible-gaming/limits",
        json={"sessionReminderMinutes": 45},
        headers=headers,
    )
    assert invalid.status_code == 422
