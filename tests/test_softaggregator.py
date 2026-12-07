from __future__ import annotations

from decimal import Decimal
import time
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.core.seed import SEED_GAMES
from app.integrations.softaggregator.security import (
    HMAC_SIGNATURE_HEADER,
    compute_md5_key,
    compute_query_hmac,
)
from app.models import Game, GameSession, GameSessionStatus, User


async def _seed_super_ace(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> Game:
    async with db_session_factory() as session:
        existing = await session.scalar(select(Game).where(Game.slug == "super-ace"))
        if existing is not None:
            return existing
        game = Game(**SEED_GAMES[0])
        session.add(game)
        await session.commit()
        await session.refresh(game)
        return game


async def _register_and_deposit(
    client: AsyncClient,
    deposit_bdt: str | None = "2500.50",
) -> tuple[str, str, dict[str, str]]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "username": "sa_player_01",
            "email": "sa_player@example.com",
            "phone": "01733445566",
            "password": "SafePassword123!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    if deposit_bdt is not None:
        dep = await client.post(
            "/api/v1/wallet/deposit",
            json={
                "amountBDT": deposit_bdt,
                "method": "bkash",
                "accountRef": "01733445566",
            },
            headers=headers,
        )
        assert dep.status_code == 201, dep.text
    return body["user"]["id"], body["user"]["username"], headers


def _signed_params(
    params: dict[str, str],
    *,
    timestamp: int | None = None,
    salt_key: str | None = None,
    with_hmac_header: bool = False,
) -> tuple[dict[str, str], dict[str, str]]:
    settings = get_settings()
    salt = salt_key if salt_key is not None else settings.softaggregator_salt_key
    ts = str(int(time.time()) if timestamp is None else timestamp)
    full = {**params, "timestamp": ts, "key": compute_md5_key(ts, salt)}
    headers: dict[str, str] = {}
    if with_hmac_header:
        headers[HMAC_SIGNATURE_HEADER] = compute_query_hmac(full, salt)
    return full, headers


@pytest.mark.asyncio
async def test_1_session_launch_accepts_mobile_device_and_caches_redis(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    await _seed_super_ace(db_session_factory)
    _, _, headers = await _register_and_deposit(client, "2500.50")

    res = await client.post(
        "/api/v1/games/super-ace/session",
        json={"device": "mobile"},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["gameSlug"] == "super-ace"
    assert body["serverBalanceBDT"] == 2500.50
    assert body["launchUrl"] == f"/mock-frame/super-ace?sessionId={body['sessionId']}"

    async with db_session_factory() as session:
        db_sess = await session.scalar(
            select(GameSession).where(GameSession.session_token == body["sessionId"])
        )
        assert db_sess is not None
        assert db_sess.status == GameSessionStatus.ACTIVE

    cached = await test_redis.get_json(RedisKeys.session(body["sessionId"]))
    assert cached is not None
    assert cached["game_slug"] == "super-ace"


@pytest.mark.asyncio
async def test_2_md5_key_replay_window_hmac_header_and_ip_allowlist(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, username, _ = await _register_and_deposit(client, "1000")

    # Wrong md5 key -> error 2
    bad_params, _ = _signed_params(
        {"username": username, "currency": "BDT", "action": "balance"},
        salt_key="wrong-salt",
    )
    r_bad = await client.get("/api/v1/callbacks/softaggregator", params=bad_params)
    assert r_bad.status_code == 200
    assert r_bad.json() == {"error": 2, "balance": 0}

    # Expired timestamp (> 30s) -> error 2
    old_params, _ = _signed_params(
        {"username": username, "currency": "BDT", "action": "balance"},
        timestamp=int(time.time()) - 120,
    )
    r_old = await client.get("/api/v1/callbacks/softaggregator", params=old_params)
    assert r_old.json() == {"error": 2, "balance": 0}

    # Valid X-Signature HMAC passes; invalid X-Signature fails
    ok_params, ok_headers = _signed_params(
        {"username": username, "currency": "BDT", "action": "balance"},
        with_hmac_header=True,
    )
    r_hmac_ok = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=ok_params,
        headers=ok_headers,
    )
    assert r_hmac_ok.json() == {"error": 0, "balance": 100000}

    r_hmac_bad = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=ok_params,
        headers={HMAC_SIGNATURE_HEADER: "deadbeef"},
    )
    assert r_hmac_bad.json() == {"error": 2, "balance": 0}

    # IP allowlist enforcement
    settings = get_settings()
    monkeypatch.setattr(settings, "softaggregator_allowed_ips", "85.122.129.59")

    r_ip_blocked = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=ok_params,
        headers={"X-Forwarded-For": "1.2.3.4"},
    )
    assert r_ip_blocked.json() == {"error": 2, "balance": 0}

    r_ip_ok = await client.get(
        "/api/v1/callbacks/softaggregator",
        params=ok_params,
        headers={"X-Forwarded-For": "85.122.129.59, 10.0.0.1"},
    )
    assert r_ip_ok.json() == {"error": 0, "balance": 100000}


@pytest.mark.asyncio
async def test_3_non_bdt_currency_rejected_and_balance_in_paisa(
    client: AsyncClient,
) -> None:
    _, username, _ = await _register_and_deposit(client, "2500.50")

    usd_params, _ = _signed_params(
        {"username": username, "currency": "USD", "action": "balance"}
    )
    r_usd = await client.get("/api/v1/callbacks/softaggregator", params=usd_params)
    assert r_usd.json() == {"error": 2, "balance": 0}

    bdt_params, _ = _signed_params(
        {"username": username, "currency": "BDT", "action": "balance"}
    )
    r_bdt = await client.get("/api/v1/callbacks/softaggregator", params=bdt_params)
    assert r_bdt.json() == {"error": 0, "balance": 250050}


@pytest.mark.asyncio
async def test_4_debit_idempotent_bonus_fs_unknown_type_insufficient_and_rg(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_super_ace(db_session_factory)
    user_id, username, auth_headers = await _register_and_deposit(client, "1000.00")

    # Debit 250.50 BDT (25050 paisa) with arbitrary unknown type -> accepted
    p_deb, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "25050",
            "call_id": "call-deb-001",
            "round_id": "rnd-001",
            "type": "mystery_drop_v2",
            "game_id": "sa_jili_super_ace",
        }
    )
    r1 = await client.get("/api/v1/callbacks/softaggregator", params=p_deb)
    assert r1.json() == {"error": 0, "balance": 74950}

    # Replay same call_id -> idempotent, no double debit
    r2 = await client.get("/api/v1/callbacks/softaggregator", params=p_deb)
    assert r2.json() == {"error": 0, "balance": 74950}

    # type=bonus_fs -> 0 deduction
    p_fs, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "5000",
            "call_id": "call-fs-001",
            "round_id": "rnd-fs-1",
            "type": "bonus_fs",
            "game_id": "sa_jili_super_ace",
        }
    )
    r_fs = await client.get("/api/v1/callbacks/softaggregator", params=p_fs)
    assert r_fs.json() == {"error": 0, "balance": 74950}

    # Insufficient funds -> error 1 + current balance
    p_insuff, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "90000",
            "call_id": "call-insuff-001",
            "round_id": "rnd-002",
        }
    )
    r_insuff = await client.get("/api/v1/callbacks/softaggregator", params=p_insuff)
    assert r_insuff.json() == {"error": 1, "balance": 74950}

    # Self-exclusion -> error 2 + current balance
    await client.post(
        "/api/v1/responsible-gaming/self-exclude",
        json={"duration": "6m", "confirmedConsequences": True},
        headers=auth_headers,
    )
    p_rg, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "1000",
            "call_id": "call-rg-001",
            "round_id": "rnd-003",
        }
    )
    r_rg = await client.get("/api/v1/callbacks/softaggregator", params=p_rg)
    assert r_rg.json() == {"error": 2, "balance": 74950}

    async with db_session_factory() as session:
        user = await session.scalar(select(User).where(User.id == uuid.UUID(user_id)))
        assert user is not None
        assert user.total_wagered_bdt == Decimal("250.50")


@pytest.mark.asyncio
async def test_5_credit_standalone_without_prior_debit_and_rb_rollback(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_super_ace(db_session_factory)
    _, username, _ = await _register_and_deposit(client, "1000.00")

    # Standalone credit (e.g., free spin / jackpot) with NO prior debit
    p_cred, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "credit",
            "amount": "50025",
            "call_id": "call-cred-standalone-1",
            "round_id": "rnd-fs-win",
            "type": "bonus_fs",
            "game_id": "sa_jili_super_ace",
        }
    )
    rc1 = await client.get("/api/v1/callbacks/softaggregator", params=p_cred)
    assert rc1.json() == {"error": 0, "balance": 150025}

    # Replay credit -> idempotent
    rc2 = await client.get("/api/v1/callbacks/softaggregator", params=p_cred)
    assert rc2.json() == {"error": 0, "balance": 150025}

    # Debit 300.00 BDT then rollback with rb=1
    p_deb, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "30000",
            "call_id": "call-deb-rb-1",
            "round_id": "rnd-rb-1",
            "game_id": "sa_jili_super_ace",
        }
    )
    assert (await client.get("/api/v1/callbacks/softaggregator", params=p_deb)).json() == {
        "error": 0,
        "balance": 120025,
    }

    p_rb, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "30000",
            "call_id": "call-deb-rb-1",
            "round_id": "rnd-rb-1",
            "rb": "1",
            "game_id": "sa_jili_super_ace",
        }
    )
    rb1 = await client.get("/api/v1/callbacks/softaggregator", params=p_rb)
    assert rb1.json() == {"error": 0, "balance": 150025}

    # Replay rollback -> idempotent
    rb2 = await client.get("/api/v1/callbacks/softaggregator", params=p_rb)
    assert rb2.json() == {"error": 0, "balance": 150025}

    # Rollback for non-existent debit -> safe error 0, unchanged balance
    p_rb_miss, _ = _signed_params(
        {
            "username": username,
            "currency": "BDT",
            "action": "debit",
            "amount": "10000",
            "call_id": "never-happened-call",
            "round_id": "never-happened-rnd",
            "rb": "1",
        }
    )
    rb_miss = await client.get("/api/v1/callbacks/softaggregator", params=p_rb_miss)
    assert rb_miss.json() == {"error": 0, "balance": 150025}


@pytest.mark.asyncio
async def test_6_sandbox_bet_works_in_sandbox_and_returns_403_in_live_mode(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_super_ace(db_session_factory)
    _, _, auth_headers = await _register_and_deposit(client, "1000")

    ok = await client.post(
        "/api/v1/games/sandbox-bet",
        json={"gameSlug": "super-ace", "amountBDT": "100"},
        headers=auth_headers,
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["balance"]["availableBDT"] == 900.0

    settings = get_settings()
    monkeypatch.setattr(settings, "softaggregator_mode", "live")

    blocked = await client.post(
        "/api/v1/games/sandbox-bet",
        json={"gameSlug": "super-ace", "amountBDT": "100"},
        headers=auth_headers,
    )
    assert blocked.status_code == 403
