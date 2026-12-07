from __future__ import annotations

from decimal import Decimal
import json
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient, RedisKeys
from app.core.seed import SEED_GAMES, build_seed_crash_rounds
from app.models import CrashRound, Game
from app.services.catalog_service import PROVIDERS_CACHE_KEY
from app.services.wallet_service import apply_game_debit


async def _seed_catalog_and_crash(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with db_session_factory() as session:
        for game_data in SEED_GAMES:
            session.add(Game(**game_data))
        for round_data in build_seed_crash_rounds():
            session.add(CrashRound(**round_data))
        await session.commit()


@pytest.mark.asyncio
async def test_1_games_paginates_24_seeded_titles_with_camel_case_keys(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get("/api/v1/games")
    assert res.status_code == 200, res.text
    body = res.json()

    assert body["total"] == 24
    assert body["page"] == 1
    assert body["pageSize"] == 15
    assert body["totalPages"] == 2
    assert len(body["items"]) == 15

    first = body["items"][0]
    for key in (
        "id",
        "slug",
        "title",
        "provider",
        "providerSlug",
        "category",
        "thumbnailUrl",
        "accentColor",
        "rtp",
        "volatility",
        "isFeatured",
        "isPopular",
        "minBetBDT",
        "maxBetBDT",
        "launchUrl",
        "description",
        "rulesSummary",
    ):
        assert key in first

    page2 = await client.get("/api/v1/games?page=2&pageSize=15")
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 9


@pytest.mark.asyncio
async def test_2_games_filters_by_category_provider_and_search(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get(
        "/api/v1/games?category=slots&provider=jili&search=super"
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    assert body["items"][0]["slug"] == "super-ace"
    assert body["items"][0]["providerSlug"] == "jili"
    assert body["items"][0]["category"] == "slots"


@pytest.mark.asyncio
async def test_3_game_detail_returns_200_and_404_for_missing(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    found = await client.get("/api/v1/games/super-ace")
    assert found.status_code == 200
    assert found.json()["title"] == "Super Ace"

    missing = await client.get("/api/v1/games/does-not-exist")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_4_related_games_returns_6_excluding_current(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get("/api/v1/games/super-ace/related?limit=6")
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 6
    assert all(item["slug"] != "super-ace" for item in items)


@pytest.mark.asyncio
async def test_5_providers_returns_grouped_counts_and_caches_in_redis(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get("/api/v1/providers")
    assert res.status_code == 200
    providers = res.json()
    assert len(providers) == 8
    assert sum(p["gameCount"] for p in providers) == 24

    cached = await test_redis.get_json(PROVIDERS_CACHE_KEY)
    assert isinstance(cached, list)
    assert len(cached) == 8


@pytest.mark.asyncio
async def test_6_lobby_feeds_and_jackpot_increment_on_debit(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    slides = await client.get("/api/v1/lobby/hero-slides")
    assert slides.status_code == 200
    assert len(slides.json()) == 3

    winners = await client.get("/api/v1/lobby/live-winners")
    assert winners.status_code == 200
    assert len(winners.json()) >= 8
    assert winners.json()[0]["payoutBDT"] > 0

    jp_before = await client.get("/api/v1/lobby/jackpot")
    assert jp_before.status_code == 200
    before_amt = jp_before.json()["amountBDT"]
    assert jp_before.json()["currency"] == "BDT"

    # Register, deposit, and settle a 1,000 BDT bet -> jackpot grows by 10 BDT (1%)
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "username": "jp_tester",
            "email": "jp@example.com",
            "phone": "01744556677",
            "password": "SafePassword123!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    user_id = uuid.UUID(reg.json()["user"]["id"])
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "2000", "method": "bkash", "accountRef": "01744556677"},
        headers=headers,
    )

    async with db_session_factory() as session:
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("1000.00"),
            idempotency_key="jp-bet-001",
            provider_round_id="rnd-jp-1",
            game_slug="super-ace",
        )

    jp_after = await client.get("/api/v1/lobby/jackpot")
    assert jp_after.status_code == 200
    assert jp_after.json()["amountBDT"] == before_amt + 10.0


@pytest.mark.asyncio
async def test_7_crash_history_returns_latest_20_newest_first_and_caches_redis(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get("/api/v1/crash/history")
    assert res.status_code == 200
    rounds = res.json()
    assert len(rounds) == 20
    assert rounds[0]["roundNumber"] > rounds[-1]["roundNumber"]

    cached = await test_redis.get_json(RedisKeys.CRASH_HISTORY)
    assert isinstance(cached, list)
    assert len(cached) == 20


@pytest.mark.asyncio
async def test_8_crash_live_bets_returns_shared_bets_with_valid_statuses(
    client: AsyncClient,
) -> None:
    res = await client.get("/api/v1/crash/live-bets")
    assert res.status_code == 200
    bets = res.json()
    assert len(bets) == 18
    valid_statuses = {"active", "cashed_out", "busted"}
    assert all(b["status"] in valid_statuses and b["betBDT"] > 0 for b in bets)


@pytest.mark.asyncio
async def test_9_crash_sse_stream_emits_valid_snapshots_and_closes_cleanly(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_catalog_and_crash(db_session_factory)

    res = await client.get("/api/v1/crash/stream?max_events=2&interval_seconds=0.1")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")

    blocks = [b.strip() for b in res.text.strip().split("\n\n") if b.strip()]
    assert len(blocks) == 2

    for block in blocks:
        lines = block.splitlines()
        assert lines[0] == "event: crash_snapshot"
        assert lines[1].startswith("data: ")
        payload = json.loads(lines[1][len("data: ") :])
        assert len(payload["rounds"]) == 20
        assert len(payload["liveBets"]) == 18
        assert payload["serverTime"]
