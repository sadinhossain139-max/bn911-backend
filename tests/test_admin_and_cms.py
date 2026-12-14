from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.core.seed import (
    SEED_GAMES,
    SEED_HERO_BANNERS,
    SEED_PAYMENT_CHANNELS,
    SEED_PROMOTIONS,
    SEED_SITE_NOTICES,
    SEED_VIP_TIERS,
    seed_all,
)
from app.models import (
    Game,
    HeroBanner,
    Notification,
    PaymentChannel,
    SiteNotice,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
    Wallet,
)


async def _register_user(
    client: AsyncClient,
    *,
    username: str,
    email: str,
    phone: str,
    password: str = "StrongPass123!",
    referral_code: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "username": username,
        "email": email,
        "phone": phone,
        "password": password,
        "is_age_verified": True,
        "accepted_terms": True,
    }
    if referral_code is not None:
        payload["referralCode"] = referral_code
    resp = await client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_1_admin_guard_and_bootstrap_email_on_register_and_login(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Normal player cannot access admin routes
    player = await _register_user(
        client,
        username="regular_player",
        email="player1@example.com",
        phone="01710000001",
    )
    assert player["user"]["isAdmin"] is False
    player_headers = {"Authorization": f"Bearer {player['access_token']}"}

    forbidden = await client.get("/api/v1/admin/overview", headers=player_headers)
    assert forbidden.status_code == 403

    # 2. Registering with ADMIN_BOOTSTRAP_EMAIL auto-promotes to admin
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "owner@bn911.com")
    get_settings.cache_clear()
    try:
        owner = await _register_user(
            client,
            username="bn911_owner",
            email="Owner@BN911.com",
            phone="01710000002",
        )
        assert owner["user"]["isAdmin"] is True
        owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
        ok_resp = await client.get("/api/v1/admin/overview", headers=owner_headers)
        assert ok_resp.status_code == 200

        # 3. Existing non-admin user promoted when logging in after ADMIN_BOOTSTRAP_EMAIL matches
        monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "player1@example.com")
        get_settings.cache_clear()
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "player1@example.com", "password": "StrongPass123!"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["user"]["isAdmin"] is True
        promoted_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}
        ok_after_login = await client.get("/api/v1/admin/overview", headers=promoted_headers)
        assert ok_after_login.status_code == 200
    finally:
        monkeypatch.delenv("ADMIN_BOOTSTRAP_EMAIL", raising=False)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_2_payment_channels_crud_and_public_filtering(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin@bn911.com")
    get_settings.cache_clear()
    try:
        admin = await _register_user(
            client,
            username="channel_admin",
            email="admin@bn911.com",
            phone="01710000010",
        )
    finally:
        monkeypatch.delenv("ADMIN_BOOTSTRAP_EMAIL", raising=False)
        get_settings.cache_clear()

    admin_headers = {"Authorization": f"Bearer {admin['access_token']}"}

    # Unsupported method rejected (422)
    bad_method = await client.post(
        "/api/v1/admin/payment-channels",
        json={
            "method": "crypto",
            "label": "USDT TRC20",
            "accountNumber": "T1234567890",
            "accountType": "personal",
            "instructionBn": "Send USDT",
        },
        headers=admin_headers,
    )
    assert bad_method.status_code == 422

    bad_rocket = await client.post(
        "/api/v1/admin/payment-channels",
        json={
            "method": "rocket",
            "label": "Rocket Personal",
            "accountNumber": "01900000001",
            "accountType": "personal",
            "instructionBn": "Send Money",
        },
        headers=admin_headers,
    )
    assert bad_rocket.status_code == 422

    # Create bKash & Nagad channels
    ch_nagad = await client.post(
        "/api/v1/admin/payment-channels",
        json={
            "method": "nagad",
            "label": "Nagad Personal",
            "accountNumber": "01811112222",
            "accountType": "personal",
            "instructionBn": "Send Money করে TrxID দিন।",
            "minDepositBDT": "200",
            "maxDepositBDT": "50000",
            "isActive": True,
            "sortOrder": 2,
        },
        headers=admin_headers,
    )
    assert ch_nagad.status_code == 201, ch_nagad.text
    nagad_id = ch_nagad.json()["id"]

    ch_bkash = await client.post(
        "/api/v1/admin/payment-channels",
        json={
            "method": "bkash",
            "label": "bKash Agent",
            "accountNumber": "01711112222",
            "accountType": "agent",
            "instructionBn": "Cash Out করে TrxID দিন।",
            "minDepositBDT": "500",
            "maxDepositBDT": "100000",
            "isActive": True,
            "sortOrder": 1,
        },
        headers=admin_headers,
    )
    assert ch_bkash.status_code == 201, ch_bkash.text
    bkash_id = ch_bkash.json()["id"]

    # Public endpoint returns active channels ordered by sortOrder
    pub = await client.get("/api/v1/wallet/payment-channels")
    assert pub.status_code == 200
    pub_items = pub.json()
    assert [c["id"] for c in pub_items] == [bkash_id, nagad_id]
    assert pub_items[0]["method"] == "bkash"
    assert pub_items[0]["accountType"] == "agent"

    # PATCH to deactivate bKash and update Nagad number
    patch_bkash = await client.patch(
        f"/api/v1/admin/payment-channels/{bkash_id}",
        json={"isActive": False},
        headers=admin_headers,
    )
    assert patch_bkash.status_code == 200
    assert patch_bkash.json()["isActive"] is False

    patch_nagad = await client.patch(
        f"/api/v1/admin/payment-channels/{nagad_id}",
        json={"accountNumber": "01899998888", "maxDepositBDT": "75000"},
        headers=admin_headers,
    )
    assert patch_nagad.status_code == 200
    assert patch_nagad.json()["accountNumber"] == "01899998888"
    assert patch_nagad.json()["maxDepositBDT"] == 75000.0

    # Public list now excludes deactivated bKash channel
    pub_after = await client.get("/api/v1/wallet/payment-channels")
    assert pub_after.status_code == 200
    assert [c["id"] for c in pub_after.json()] == [nagad_id]

    # Admin still sees both channels
    all_admin = await client.get("/api/v1/admin/payment-channels", headers=admin_headers)
    assert all_admin.status_code == 200
    assert len(all_admin.json()) == 2

    # Delete bKash channel
    del_resp = await client.delete(
        f"/api/v1/admin/payment-channels/{bkash_id}",
        headers=admin_headers,
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True


@pytest.mark.asyncio
async def test_3_manual_pending_deposit_and_admin_approve_reject_flows(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "admin_tx@bn911.com")
    get_settings.cache_clear()
    try:
        admin = await _register_user(
            client,
            username="tx_admin",
            email="admin_tx@bn911.com",
            phone="01720000001",
        )
    finally:
        monkeypatch.delenv("ADMIN_BOOTSTRAP_EMAIL", raising=False)
        get_settings.cache_clear()

    admin_headers = {"Authorization": f"Bearer {admin['access_token']}"}
    player = await _register_user(
        client,
        username="tx_player",
        email="player_tx@example.com",
        phone="01720000002",
    )
    player_id = uuid.UUID(player["user"]["id"])
    player_headers = {"Authorization": f"Bearer {player['access_token']}"}

    # Admin creates active bKash channel (min 500, max 25000)
    ch_resp = await client.post(
        "/api/v1/admin/payment-channels",
        json={
            "method": "bkash",
            "label": "bKash Personal #1",
            "accountNumber": "01733334444",
            "accountType": "personal",
            "instructionBn": "Send Money করে TrxID দিন।",
            "minDepositBDT": "500",
            "maxDepositBDT": "25000",
            "isActive": True,
            "sortOrder": 1,
        },
        headers=admin_headers,
    )
    assert ch_resp.status_code == 201
    channel_id = ch_resp.json()["id"]

    # Below channel minimum rejected (400)
    too_low = await client.post(
        "/api/v1/wallet/deposit",
        json={
            "amountBDT": "300",
            "channelId": channel_id,
            "senderAccount": "01720000002",
            "trxId": "TRXLOW001",
        },
        headers=player_headers,
    )
    assert too_low.status_code == 400

    # Valid manual deposit creates PENDING tx without crediting wallet
    pending_dep = await client.post(
        "/api/v1/wallet/deposit",
        json={
            "amountBDT": "3500.00",
            "channelId": channel_id,
            "senderAccount": "01720000002",
            "trxId": "BKA99887766",
        },
        headers=player_headers,
    )
    assert pending_dep.status_code == 201, pending_dep.text
    dep_body = pending_dep.json()
    assert dep_body["transaction"]["status"] == "pending"
    assert dep_body["transaction"]["senderAccount"] == "01720000002"
    assert dep_body["transaction"]["externalTrxId"] == "BKA99887766"
    assert dep_body["balance"]["availableBDT"] == 0.0
    tx_id_1 = dep_body["transaction"]["id"]

    # Duplicate TrxID is rejected (409)
    dup_dep = await client.post(
        "/api/v1/wallet/deposit",
        json={
            "amountBDT": "3500.00",
            "channelId": channel_id,
            "senderAccount": "01720000002",
            "trxId": "bka99887766",
        },
        headers=player_headers,
    )
    assert dup_dep.status_code == 409

    # Admin sees pending tx with player metadata
    queue = await client.get(
        "/api/v1/admin/transactions?type=deposit&status=pending",
        headers=admin_headers,
    )
    assert queue.status_code == 200
    q_body = queue.json()
    assert q_body["total"] == 1
    assert q_body["items"][0]["username"] == "tx_player"
    assert q_body["items"][0]["userPhone"] == "+8801720000002"
    assert q_body["items"][0]["senderAccount"] == "01720000002"
    assert q_body["items"][0]["externalTrxId"] == "BKA99887766"

    # Admin approves pending deposit -> credits wallet, syncs Redis, notifies player
    approved = await client.post(
        f"/api/v1/admin/transactions/{tx_id_1}/approve",
        json={"adminNote": "Verified in bKash app"},
        headers=admin_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["transaction"]["status"] == "completed"
    assert approved.json()["balance"]["availableBDT"] == 3500.0

    cached = await test_redis.get_json(RedisKeys.balance(str(player_id)))
    assert cached is not None
    assert cached["availableBDT"] == 3500.0

    # Double-approve is blocked (409)
    re_approve = await client.post(
        f"/api/v1/admin/transactions/{tx_id_1}/approve",
        headers=admin_headers,
    )
    assert re_approve.status_code == 409

    # Player submits second deposit, admin rejects -> status failed, balance unchanged
    dep2 = await client.post(
        "/api/v1/wallet/deposit",
        json={
            "amountBDT": "1000.00",
            "channelId": channel_id,
            "senderAccount": "01720000002",
            "trxId": "FAKE12345",
        },
        headers=player_headers,
    )
    assert dep2.status_code == 201
    tx_id_2 = dep2.json()["transaction"]["id"]

    rejected_dep = await client.post(
        f"/api/v1/admin/transactions/{tx_id_2}/reject",
        json={"reason": "TrxID not received"},
        headers=admin_headers,
    )
    assert rejected_dep.status_code == 200
    assert rejected_dep.json()["transaction"]["status"] == "failed"
    assert rejected_dep.json()["balance"]["availableBDT"] == 3500.0

    # Player sets withdrawal password prior to withdrawals
    pin_res = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "123456", "confirmPassword": "123456"},
        headers=player_headers,
    )
    assert pin_res.status_code == 200

    # Withdrawal rejects unsupported methods (rocket/crypto)
    bad_wdr = await client.post(
        "/api/v1/wallet/withdraw",
        json={"amountBDT": "500", "method": "rocket", "accountRef": "01911223344"},
        headers=player_headers,
    )
    assert bad_wdr.status_code == 422

    # Player submits withdrawal 1 -> admin rejects -> balance refunded & Redis updated
    wdr1 = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "1200.00",
            "method": "nagad",
            "accountRef": "01820000002",
            "withdrawPassword": "123456",
        },
        headers=player_headers,
    )
    assert wdr1.status_code == 201
    assert wdr1.json()["balance"]["availableBDT"] == 2300.0
    wdr1_id = wdr1.json()["transaction"]["id"]

    rejected_wdr = await client.post(
        f"/api/v1/admin/transactions/{wdr1_id}/reject",
        json={"reason": "Nagad limit reached on target number"},
        headers=admin_headers,
    )
    assert rejected_wdr.status_code == 200
    assert rejected_wdr.json()["transaction"]["status"] == "failed"
    assert rejected_wdr.json()["balance"]["availableBDT"] == 3500.0

    cached_after_refund = await test_redis.get_json(RedisKeys.balance(str(player_id)))
    assert cached_after_refund["availableBDT"] == 3500.0

    # Player submits withdrawal 2 -> admin approves -> finalized completed without double debit
    wdr2 = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "1000.00",
            "method": "bkash",
            "accountRef": "01720000002",
            "withdrawPassword": "123456",
        },
        headers=player_headers,
    )
    assert wdr2.status_code == 201
    assert wdr2.json()["balance"]["availableBDT"] == 2500.0
    wdr2_id = wdr2.json()["transaction"]["id"]

    approved_wdr = await client.post(
        f"/api/v1/admin/transactions/{wdr2_id}/approve",
        json={"adminNote": "Sent via bKash merchant"},
        headers=admin_headers,
    )
    assert approved_wdr.status_code == 200
    assert approved_wdr.json()["transaction"]["status"] == "completed"
    assert approved_wdr.json()["balance"]["availableBDT"] == 2500.0

    async with db_session_factory() as session:
        notifs = (
            await session.execute(
                select(Notification).where(Notification.user_id == player_id)
            )
        ).scalars().all()
        titles = {n.title for n in notifs}
        assert {
            "Deposit Approved",
            "Deposit Rejected",
            "Withdrawal Rejected & Refunded",
            "Withdrawal Completed",
        }.issubset(titles)


@pytest.mark.asyncio
async def test_4_cms_notices_banners_admin_overview_and_users(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ADMIN_BOOTSTRAP_EMAIL", "cms_admin@bn911.com")
    get_settings.cache_clear()
    try:
        admin = await _register_user(
            client,
            username="cms_admin",
            email="cms_admin@bn911.com",
            phone="01730000001",
        )
    finally:
        monkeypatch.delenv("ADMIN_BOOTSTRAP_EMAIL", raising=False)
        get_settings.cache_clear()

    admin_headers = {"Authorization": f"Bearer {admin['access_token']}"}
    await _register_user(
        client,
        username="findme_user",
        email="findme@example.com",
        phone="01730000002",
    )

    # Notices CRUD
    n1 = await client.post(
        "/api/v1/admin/notices",
        json={
            "title": "Urgent Maintenance",
            "body": "Scheduled update completed.",
            "badge": "জরুরি নোটিশ",
            "ctaLabel": "Go",
            "ctaHref": "/promotions",
            "isActive": True,
            "sortOrder": 1,
        },
        headers=admin_headers,
    )
    assert n1.status_code == 201
    n1_id = n1.json()["id"]

    n2 = await client.post(
        "/api/v1/admin/notices",
        json={
            "title": "Hidden Draft Notice",
            "body": "Not visible publicly.",
            "isActive": False,
            "sortOrder": 0,
        },
        headers=admin_headers,
    )
    assert n2.status_code == 201

    pub_notices = await client.get("/api/v1/cms/notices")
    assert pub_notices.status_code == 200
    assert [n["id"] for n in pub_notices.json()] == [n1_id]

    upd_notice = await client.patch(
        f"/api/v1/admin/notices/{n1_id}",
        json={"title": "Updated Notice Title", "imageUrl": None},
        headers=admin_headers,
    )
    assert upd_notice.status_code == 200
    assert upd_notice.json()["title"] == "Updated Notice Title"

    # Banners CRUD
    b1 = await client.post(
        "/api/v1/admin/banners",
        json={
            "title": "Hero 1",
            "subtitle": "Sub 1",
            "imageUrl": "/assets/banners/welcome-bonus.svg",
            "ctaHref": "/promotions",
            "isActive": True,
            "sortOrder": 1,
        },
        headers=admin_headers,
    )
    assert b1.status_code == 201
    b1_id = b1.json()["id"]

    b2 = await client.post(
        "/api/v1/admin/banners",
        json={
            "title": "Hero Inactive",
            "imageUrl": "/assets/banners/hidden.svg",
            "isActive": False,
            "sortOrder": 0,
        },
        headers=admin_headers,
    )
    assert b2.status_code == 201

    pub_banners = await client.get("/api/v1/cms/banners")
    assert pub_banners.status_code == 200
    assert [b["id"] for b in pub_banners.json()] == [b1_id]

    del_b = await client.delete(f"/api/v1/admin/banners/{b1_id}", headers=admin_headers)
    assert del_b.status_code == 200
    del_n = await client.delete(f"/api/v1/admin/notices/{n1_id}", headers=admin_headers)
    assert del_n.status_code == 200

    # Admin users search
    users_resp = await client.get(
        "/api/v1/admin/users?search=findme&page=1&pageSize=10",
        headers=admin_headers,
    )
    assert users_resp.status_code == 200
    u_body = users_resp.json()
    assert u_body["total"] == 1
    assert u_body["items"][0]["username"] == "findme_user"
    assert u_body["items"][0]["availableBDT"] == 0.0
    assert u_body["items"][0]["referralCode"].startswith("BN")

    # Overview reflects users & active counts
    ov = await client.get("/api/v1/admin/overview", headers=admin_headers)
    assert ov.status_code == 200
    assert ov.json()["totalUsers"] == 2
    assert ov.json()["activeNoticesCount"] == 0
    assert ov.json()["activeBannersCount"] == 0


@pytest.mark.asyncio
async def test_5_referral_registration_and_summary(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    inviter = await _register_user(
        client,
        username="inviter_bd",
        email="inviter@example.com",
        phone="01740000001",
    )
    inviter_code = inviter["user"]["referralCode"]
    assert len(inviter_code) == 8
    assert inviter_code.startswith("BN")
    inviter_id = uuid.UUID(inviter["user"]["id"])
    inviter_headers = {"Authorization": f"Bearer {inviter['access_token']}"}

    # Referred player joins with inviter's code (lowercase accepted & normalized)
    ref1 = await _register_user(
        client,
        username="friend_one",
        email="friend1@example.com",
        phone="01740000002",
        referral_code=inviter_code.lower(),
    )
    ref1_id = uuid.UUID(ref1["user"]["id"])

    # Invalid referral code does not break registration
    ref_bad = await _register_user(
        client,
        username="friend_invalid",
        email="friendbad@example.com",
        phone="01740000003",
        referral_code="NOPE9999",
    )
    assert ref_bad["user"]["username"] == "friend_invalid"

    # Give friend_one a completed deposit + give inviter a referral bonus tx
    async with db_session_factory() as session:
        ref1_user = await session.scalar(select(User).where(User.id == ref1_id))
        assert ref1_user is not None
        assert ref1_user.referred_by_user_id == inviter_id

        bad_user = await session.scalar(
            select(User).where(User.id == uuid.UUID(ref_bad["user"]["id"]))
        )
        assert bad_user is not None
        assert bad_user.referred_by_user_id is None

        session.add(
            Transaction(
                id=uuid.uuid4(),
                user_id=ref1_id,
                type=TransactionType.DEPOSIT,
                amount_bdt=Decimal("500.00"),
                balance_before_bdt=Decimal("0.00"),
                balance_after_bdt=Decimal("500.00"),
                status=TransactionStatus.COMPLETED,
                reference="BN-DEP-REF1",
                created_at=datetime.now(timezone.utc),
            )
        )
        session.add(
            Transaction(
                id=uuid.uuid4(),
                user_id=inviter_id,
                type=TransactionType.BONUS,
                amount_bdt=Decimal("250.00"),
                balance_before_bdt=Decimal("0.00"),
                balance_after_bdt=Decimal("250.00"),
                status=TransactionStatus.COMPLETED,
                reference="BN-BON-REF1",
                note="Referral bonus credit for friend_one",
                created_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()

    summary = await client.get("/api/v1/referral/me", headers=inviter_headers)
    assert summary.status_code == 200, summary.text
    s_body = summary.json()
    assert s_body["referralCode"] == inviter_code
    assert s_body["referralLink"].endswith(f"/auth/register?ref={inviter_code}")
    assert s_body["totalReferredCount"] == 1
    assert s_body["activeReferredCount"] == 1
    assert s_body["totalBonusEarnedBDT"] == 250.0
    assert len(s_body["referrals"]) == 1
    assert s_body["referrals"][0]["usernameMasked"] != "friend_one"
    assert s_body["referrals"][0]["usernameMasked"].startswith("fri***")
    assert s_body["referrals"][0]["isActive"] is True


@pytest.mark.asyncio
async def test_6_seed_all_is_idempotent_on_sqlite(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with db_session_factory() as session:
        first = await seed_all(session)
        assert first["games"] == len(SEED_GAMES)
        assert first["vip_tiers"] == len(SEED_VIP_TIERS)
        assert first["promotions"] == len(SEED_PROMOTIONS)
        assert first["payment_channels"] == len(SEED_PAYMENT_CHANNELS)
        assert first["site_notices"] == len(SEED_SITE_NOTICES)
        assert first["hero_banners"] == len(SEED_HERO_BANNERS)

        # Second call does not duplicate rows
        await seed_all(session)

        assert int(await session.scalar(select(func.count(Game.id))) or 0) == len(SEED_GAMES)
        assert (
            int(await session.scalar(select(func.count(PaymentChannel.id))) or 0)
            == len(SEED_PAYMENT_CHANNELS)
        )
        assert (
            int(await session.scalar(select(func.count(SiteNotice.id))) or 0)
            == len(SEED_SITE_NOTICES)
        )
        assert (
            int(await session.scalar(select(func.count(HeroBanner.id))) or 0)
            == len(SEED_HERO_BANNERS)
        )
