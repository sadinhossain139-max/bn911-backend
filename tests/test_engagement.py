from __future__ import annotations

from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient, RedisKeys
from app.core.seed import SEED_GAMES, SEED_PROMOTIONS
from app.models import Game, Promotion, User
from app.services.engagement_service import VIP_TIERS_CACHE_KEY


async def _seed_promotions(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with db_session_factory() as session:
        for promo_data in SEED_PROMOTIONS:
            session.add(Promotion(**promo_data))
        await session.commit()


async def _register_user(
    client: AsyncClient,
    *,
    username: str,
    email: str,
    phone: str,
) -> tuple[uuid.UUID, dict[str, str]]:
    res = await client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": email,
            "phone": phone,
            "password": "SafePassword123!",
            "is_age_verified": True,
            "accepted_terms": True,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return uuid.UUID(body["user"]["id"]), {
        "Authorization": f"Bearer {body['access_token']}"
    }


@pytest.mark.asyncio
async def test_1_get_promotions_returns_seeded_camel_case_contract(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_promotions(db_session_factory)

    res = await client.get("/api/v1/promotions")
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 6
    first = items[0]
    for key in (
        "id",
        "slug",
        "title",
        "category",
        "headlineAmount",
        "summary",
        "wageringRequirement",
        "minDepositBDT",
        "expiresAt",
        "terms",
    ):
        assert key in first


@pytest.mark.asyncio
async def test_2_claim_promotion_creates_notification_lists_my_and_blocks_duplicate(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_promotions(db_session_factory)
    _, headers = await _register_user(
        client,
        username="promo_user",
        email="promo@example.com",
        phone="01711112222",
    )

    claim = await client.post(
        "/api/v1/promotions/welcome-deposit-match/claim",
        headers=headers,
    )
    assert claim.status_code == 201, claim.text
    body = claim.json()
    assert body["promotionSlug"] == "welcome-deposit-match"
    assert body["status"] == "active"
    assert body["wageringProgressBDT"] == 0.0

    my_promos = await client.get("/api/v1/promotions/my", headers=headers)
    assert my_promos.status_code == 200
    assert len(my_promos.json()) == 1
    assert my_promos.json()[0]["promotionSlug"] == "welcome-deposit-match"

    # Promo notification created
    notifs = await client.get("/api/v1/notifications", headers=headers)
    assert notifs.status_code == 200
    assert any(n["category"] == "promo" for n in notifs.json())

    # Duplicate claim blocked (409)
    dup = await client.post(
        "/api/v1/promotions/welcome-deposit-match/claim",
        headers=headers,
    )
    assert dup.status_code == 409


@pytest.mark.asyncio
async def test_3_self_excluded_player_cannot_claim_promotion(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_promotions(db_session_factory)
    _, headers = await _register_user(
        client,
        username="excluded_promo",
        email="excl_promo@example.com",
        phone="01722223333",
    )

    await client.post(
        "/api/v1/responsible-gaming/self-exclude",
        json={"duration": "6m", "confirmedConsequences": True},
        headers=headers,
    )

    blocked = await client.post(
        "/api/v1/promotions/welcome-deposit-match/claim",
        headers=headers,
    )
    assert blocked.status_code == 403


@pytest.mark.asyncio
async def test_4_vip_tiers_cached_and_vip_me_calculates_progress(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers = await _register_user(
        client,
        username="vip_user",
        email="vip@example.com",
        phone="01733334444",
    )

    tiers_res = await client.get("/api/v1/vip/tiers")
    assert tiers_res.status_code == 200
    tiers = tiers_res.json()
    assert [t["name"] for t in tiers] == [
        "Bronze",
        "Silver",
        "Gold",
        "Platinum",
        "Diamond",
    ]

    cached = await test_redis.get_json(VIP_TIERS_CACHE_KEY)
    assert isinstance(cached, list)
    assert len(cached) == 5

    # Set total_wagered_bdt to 125,000 (50% of Silver 250,000 threshold)
    async with db_session_factory() as session:
        user = await session.scalar(select(User).where(User.id == user_id))
        assert user is not None
        user.total_wagered_bdt = Decimal("125000.00")
        await session.commit()

    vip_me = await client.get("/api/v1/vip/me", headers=headers)
    assert vip_me.status_code == 200
    body = vip_me.json()
    assert body["currentTier"] == "Bronze"
    assert body["nextTier"] == "Silver"
    assert body["totalWageredBDT"] == 125000.0
    assert body["remainingWagerBDT"] == 125000.0
    assert body["vipProgressPercent"] == 50
    assert len(body["tiers"]) == 5


@pytest.mark.asyncio
async def test_5_kyc_submit_transitions_to_pending_masks_doc_and_blocks_duplicate(
    client: AsyncClient,
) -> None:
    _, headers = await _register_user(
        client,
        username="kyc_user",
        email="kyc@example.com",
        phone="01744445555",
    )

    status_before = await client.get("/api/v1/kyc/status", headers=headers)
    assert status_before.status_code == 200
    assert status_before.json()["kycStatus"] == "unverified"

    raw_doc = "NID-998877665544"
    sub = await client.post(
        "/api/v1/kyc/submit",
        json={
            "documentType": "nid",
            "fullName": "Rafiqul Islam",
            "documentNumber": raw_doc,
        },
        headers=headers,
    )
    assert sub.status_code == 200, sub.text
    assert sub.json()["kycStatus"] == "pending"

    # Notification must NOT contain raw document number
    notifs = await client.get("/api/v1/notifications", headers=headers)
    kyc_notifs = [n for n in notifs.json() if "KYC" in n["title"]]
    assert len(kyc_notifs) == 1
    assert raw_doc not in kyc_notifs[0]["message"]
    assert "****5544" in kyc_notifs[0]["message"]

    # Duplicate submission blocked (409)
    dup = await client.post(
        "/api/v1/kyc/submit",
        json={
            "documentType": "nid",
            "fullName": "Rafiqul Islam",
            "documentNumber": raw_doc,
        },
        headers=headers,
    )
    assert dup.status_code == 409


@pytest.mark.asyncio
async def test_6_notifications_read_and_read_all_are_strictly_user_scoped(
    client: AsyncClient,
) -> None:
    _, headers_a = await _register_user(
        client,
        username="notif_user_a",
        email="notifa@example.com",
        phone="01755556666",
    )
    _, headers_b = await _register_user(
        client,
        username="notif_user_b",
        email="notifb@example.com",
        phone="01766667777",
    )

    # Create two notifications for user A (via KYC + support ticket)
    await client.post(
        "/api/v1/kyc/submit",
        json={
            "documentType": "passport",
            "fullName": "User A",
            "documentNumber": "A12345678",
        },
        headers=headers_a,
    )
    await client.post(
        "/api/v1/support/tickets",
        json={"topic": "wallet", "message": "Checking my bKash deposit status."},
        headers=headers_a,
    )

    notifs_a = (await client.get("/api/v1/notifications", headers=headers_a)).json()
    assert len(notifs_a) == 2
    first_id = notifs_a[0]["id"]

    # User B cannot mark User A's notification -> 404
    cross = await client.patch(
        f"/api/v1/notifications/{first_id}/read",
        headers=headers_b,
    )
    assert cross.status_code == 404

    # User A marks first read -> 200
    one = await client.patch(
        f"/api/v1/notifications/{first_id}/read",
        headers=headers_a,
    )
    assert one.status_code == 200
    assert one.json()["read"] is True

    # User A marks remaining read via read-all -> updatedCount == 1
    all_read = await client.post("/api/v1/notifications/read-all", headers=headers_a)
    assert all_read.status_code == 200
    assert all_read.json()["updatedCount"] == 1


@pytest.mark.asyncio
async def test_7_support_tickets_create_and_list_scoped_to_owner(
    client: AsyncClient,
) -> None:
    _, headers_a = await _register_user(
        client,
        username="sup_user_a",
        email="supa@example.com",
        phone="01777778888",
    )
    _, headers_b = await _register_user(
        client,
        username="sup_user_b",
        email="supb@example.com",
        phone="01788889999",
    )

    created = await client.post(
        "/api/v1/support/tickets",
        json={
            "topic": "kyc",
            "subject": "NID verification question",
            "message": "How long does NID document approval usually take?",
        },
        headers=headers_a,
    )
    assert created.status_code == 201, created.text
    t_body = created.json()
    assert t_body["reference"].startswith("BN-SUP-")
    assert t_body["topic"] == "kyc"
    assert t_body["status"] == "open"

    list_a = await client.get("/api/v1/support/tickets", headers=headers_a)
    assert list_a.status_code == 200
    assert len(list_a.json()) == 1

    list_b = await client.get("/api/v1/support/tickets", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json() == []


@pytest.mark.asyncio
async def test_8_rg_cooling_off_and_self_exclusion_immediately_evict_redis_sessions(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    async with db_session_factory() as session:
        session.add(Game(**SEED_GAMES[0]))
        await session.commit()

    _, headers_co = await _register_user(
        client,
        username="evict_co",
        email="evict_co@example.com",
        phone="01811112222",
    )
    sess_co = await client.post("/api/v1/games/super-ace/session", headers=headers_co)
    token_co = sess_co.json()["sessionId"]
    assert await test_redis.get_json(RedisKeys.session(token_co)) is not None

    await client.post(
        "/api/v1/responsible-gaming/cooling-off",
        json={"duration": "24h"},
        headers=headers_co,
    )
    assert await test_redis.get_json(RedisKeys.session(token_co)) is None

    _, headers_se = await _register_user(
        client,
        username="evict_se",
        email="evict_se@example.com",
        phone="01822223333",
    )
    sess_se = await client.post("/api/v1/games/super-ace/session", headers=headers_se)
    token_se = sess_se.json()["sessionId"]
    assert await test_redis.get_json(RedisKeys.session(token_se)) is not None

    await client.post(
        "/api/v1/responsible-gaming/self-exclude",
        json={"duration": "6m", "confirmedConsequences": True},
        headers=headers_se,
    )
    assert await test_redis.get_json(RedisKeys.session(token_se)) is None


@pytest.mark.asyncio
async def test_9_protected_engagement_endpoints_require_auth(
    client: AsyncClient,
) -> None:
    checks = [
        ("GET", "/api/v1/promotions/my"),
        ("GET", "/api/v1/vip/me"),
        ("GET", "/api/v1/kyc/status"),
        ("POST", "/api/v1/kyc/submit"),
        ("GET", "/api/v1/notifications"),
        ("GET", "/api/v1/support/tickets"),
        ("POST", "/api/v1/support/tickets"),
    ]
    for method, path in checks:
        res = await client.request(method, path)
        assert res.status_code == 401, f"Expected 401 on {method} {path}, got {res.status_code}"
