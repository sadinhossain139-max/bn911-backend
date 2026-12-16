from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

from httpx import AsyncClient
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.redis import RedisClient, RedisKeys
from app.core.seed import SEED_GAMES, SEED_PROMOTIONS, seed_all
from app.models import Game, Promotion, Transaction, TransactionStatus, TransactionType, Wallet
from app.services.wallet_service import apply_game_credit, apply_game_debit


async def _register(client: AsyncClient, phone: str, referral_code: str | None = None) -> tuple[uuid.UUID, dict[str, str], dict]:
    payload: dict[str, object] = {
        "phone": phone,
        "password": "SuitePassword123!",
        "isAdultConfirmed": True,
    }
    if referral_code:
        payload["referralCode"] = referral_code
    resp = await client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return (
        uuid.UUID(body["user"]["id"]),
        {"Authorization": f"Bearer {body['access_token']}"},
        body["user"],
    )


@pytest.mark.asyncio
async def test_1_deposit_100_bdt_with_promo_and_withdraw_via_ewallet(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with db_session_factory() as session:
        await seed_all(session)
        promo = await session.scalar(
            select(Promotion).where(Promotion.slug == "jili-pg-slots-drops")
        )
        assert promo is not None
        promo.min_deposit_bdt = Decimal("100.00")
        await session.commit()
        promo_id = str(promo.id)

    user_id, headers, _ = await _register(client, "01712340001")

    channels_resp = await client.get("/api/v1/wallet/payment-channels")
    assert channels_resp.status_code == 200
    channels = channels_resp.json()
    assert len(channels) == 6
    nagad_ch = next(c for c in channels if c["method"] == "nagad")

    dep_resp = await client.post(
        "/api/v1/wallet/deposit",
        json={
            "amountBDT": "100.00",
            "method": "nagad",
            "channelId": nagad_ch["id"],
            "senderAccount": "01712340001",
            "trxId": "TRX100BDT01",
            "promotionId": promo_id,
        },
        headers=headers,
    )
    assert dep_resp.status_code == 201, dep_resp.text
    dep_tx = dep_resp.json()["transaction"]
    assert dep_tx["amountBDT"] == 100.0
    assert dep_tx["status"] == "pending"
    assert "[Promo: JILI & PG Soft Daily Drops]" in (dep_tx["note"] or "")

    # Instant dev deposit of 100 BDT + set PIN + link Nagad E-wallet + 100 BDT withdraw
    dev_dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "100.00", "method": "nagad", "accountRef": "01712340001"},
        headers=headers,
    )
    assert dev_dep.status_code == 201
    assert dev_dep.json()["balance"]["availableBDT"] == 100.0

    pin_resp = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "pin1234", "confirmPassword": "pin1234"},
        headers=headers,
    )
    assert pin_resp.status_code == 200

    ew_resp = await client.post(
        "/api/v1/wallet/ewallets",
        json={
            "method": "nagad",
            "accountNumber": "+8801812340001",
            "accountName": "Rahim Uddin",
        },
        headers=headers,
    )
    assert ew_resp.status_code == 201, ew_resp.text
    ew_body = ew_resp.json()
    assert ew_body["accountNumber"] == "01812340001"
    assert ew_body["isDefault"] is True

    wdr_resp = await client.post(
        "/api/v1/wallet/withdraw",
        json={
            "amountBDT": "100.00",
            "method": "nagad",
            "ewalletId": ew_body["id"],
            "withdrawPassword": "pin1234",
        },
        headers=headers,
    )
    assert wdr_resp.status_code == 201, wdr_resp.text
    assert wdr_resp.json()["balance"]["availableBDT"] == 0.0
    assert wdr_resp.json()["transaction"]["senderAccount"] == "01812340001"
    assert "Rahim Uddin" in (wdr_resp.json()["transaction"]["note"] or "")

    list_ew = await client.get("/api/v1/wallet/ewallets", headers=headers)
    assert list_ew.status_code == 200
    assert list_ew.json()["usedWithdrawCountToday"] == 1
    assert list_ew.json()["remainingWithdrawCountToday"] == 98


@pytest.mark.asyncio
async def test_2_ewallet_max_5_per_method_duplicate_and_delete(
    client: AsyncClient,
) -> None:
    _, headers_a, _ = await _register(client, "01712340002")
    _, headers_b, _ = await _register(client, "01712340003")

    created_ids: list[str] = []
    for idx in range(5):
        res = await client.post(
            "/api/v1/wallet/ewallets",
            json={
                "method": "bkash",
                "accountNumber": f"0175555000{idx}",
                "accountName": f"User A {idx}",
            },
            headers=headers_a,
        )
        assert res.status_code == 201, res.text
        created_ids.append(res.json()["id"])

    # Duplicate blocked 409
    dup = await client.post(
        "/api/v1/wallet/ewallets",
        json={
            "method": "bkash",
            "accountNumber": "01755550000",
            "accountName": "User A Dup",
        },
        headers=headers_a,
    )
    assert dup.status_code == 409

    # 6th wallet for same method blocked 400
    sixth = await client.post(
        "/api/v1/wallet/ewallets",
        json={
            "method": "bkash",
            "accountNumber": "01755550009",
            "accountName": "User A Sixth",
        },
        headers=headers_a,
    )
    assert sixth.status_code == 400

    # Foreign user delete forbidden / 404
    foreign_del = await client.delete(
        f"/api/v1/wallet/ewallets/{created_ids[0]}",
        headers=headers_b,
    )
    assert foreign_del.status_code == 404

    # Delete first (default) promotes second
    ok_del = await client.delete(
        f"/api/v1/wallet/ewallets/{created_ids[0]}",
        headers=headers_a,
    )
    assert ok_del.status_code == 200
    after_list = (await client.get("/api/v1/wallet/ewallets", headers=headers_a)).json()
    assert len(after_list["items"]) == 4
    assert any(item["isDefault"] for item in after_list["items"])


@pytest.mark.asyncio
async def test_3_my_account_security_score_otp_and_change_login_password(
    client: AsyncClient,
    test_redis: RedisClient,
) -> None:
    user_id, headers, user_a = await _register(client, "01712340004")
    assert user_a["securityScore"] == 0
    assert user_a["securityLevel"] == "Low"

    # 1. Update Personal Info (+20)
    patch_resp = await client.patch(
        "/api/v1/profile/me",
        json={
            "withdrawerName": "Karim Ahmed",
            "displayName": "Karim911",
            "facebookId": "fb.karim911",
            "googleAccount": "karim@gmail.com",
            "whatsappNumber": "+8801712340004",
            "email": "karim@bn911.example",
        },
        headers=headers,
    )
    assert patch_resp.status_code == 200, patch_resp.text
    p1 = patch_resp.json()
    assert p1["withdrawerName"] == "Karim Ahmed"
    assert p1["facebookId"] == "fb.karim911"
    assert p1["googleAccount"] == "karim@gmail.com"
    assert p1["whatsappNumber"] == "+8801712340004"
    assert p1["securityScore"] == 20
    assert p1["securityLevel"] == "Low"

    # 2. Link E-wallet (+20 -> 40 Medium)
    ew = await client.post(
        "/api/v1/wallet/ewallets",
        json={"method": "nagad", "accountNumber": "01812340004", "accountName": "Karim Ahmed"},
        headers=headers,
    )
    assert ew.status_code == 201
    p2 = (await client.get("/api/v1/auth/me", headers=headers)).json()
    assert p2["boundEwalletsCount"] == 1
    assert p2["securityScore"] == 40
    assert p2["securityLevel"] == "Medium"

    # 3. Set Withdrawal Password (+20 -> 60 Medium)
    pin = await client.post(
        "/api/v1/profile/withdraw-password",
        json={"newPassword": "998877", "confirmPassword": "998877"},
        headers=headers,
    )
    assert pin.status_code == 200

    # 4. Phone OTP send + wrong code + valid confirm (+20 -> 80 High)
    send_phone = await client.post(
        "/api/v1/profile/verification/send",
        json={"channel": "phone"},
        headers=headers,
    )
    assert send_phone.status_code == 200, send_phone.text
    phone_code = send_phone.json()["devCode"]
    assert phone_code and len(phone_code) == 6

    bad_confirm = await client.post(
        "/api/v1/profile/verification/confirm",
        json={"channel": "phone", "code": "000000"},
        headers=headers,
    )
    assert bad_confirm.status_code == 400

    ok_phone = await client.post(
        "/api/v1/profile/verification/confirm",
        json={"channel": "phone", "code": phone_code},
        headers=headers,
    )
    assert ok_phone.status_code == 200
    assert ok_phone.json()["phoneVerified"] is True
    assert ok_phone.json()["securityScore"] == 80
    assert ok_phone.json()["securityLevel"] == "High"
    assert await test_redis.get_json(RedisKeys.verification(str(user_id), "phone")) is None

    # 5. Email OTP send + confirm (+20 -> 100 High)
    send_email = await client.post(
        "/api/v1/profile/verification/send",
        json={"channel": "email", "target": "karim@bn911.example"},
        headers=headers,
    )
    assert send_email.status_code == 200
    email_code = send_email.json()["devCode"]
    ok_email = await client.post(
        "/api/v1/profile/verification/confirm",
        json={"channel": "email", "code": email_code},
        headers=headers,
    )
    assert ok_email.status_code == 200
    assert ok_email.json()["emailVerified"] is True
    assert ok_email.json()["securityScore"] == 100

    # 6. Change Login Password + login with new password
    bad_pw = await client.post(
        "/api/v1/profile/change-password",
        json={
            "currentPassword": "WrongOldPassword!",
            "newPassword": "NewSuitePassword456!",
            "confirmPassword": "NewSuitePassword456!",
        },
        headers=headers,
    )
    assert bad_pw.status_code == 400

    ok_pw = await client.post(
        "/api/v1/profile/change-password",
        json={
            "currentPassword": "SuitePassword123!",
            "newPassword": "NewSuitePassword456!",
            "confirmPassword": "NewSuitePassword456!",
        },
        headers=headers,
    )
    assert ok_pw.status_code == 200

    login_new = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "01712340004", "password": "NewSuitePassword456!"},
    )
    assert login_new.status_code == 200


@pytest.mark.asyncio
async def test_4_personal_report_and_date_filtered_transactions(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    user_id, headers, _ = await _register(client, "01712340005")

    empty_rep = await client.get("/api/v1/profile/personal-report?range=today", headers=headers)
    assert empty_rep.status_code == 200
    assert empty_rep.json()["hasData"] is False

    # Deposit 1000, bet 400, win 650
    dep = await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "1000.00", "method": "bkash", "accountRef": "01712340005"},
        headers=headers,
    )
    assert dep.status_code == 201

    async with db_session_factory() as session:
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("400.00"),
            idempotency_key=f"tx-rep-bet-{uuid.uuid4().hex[:8]}",
            provider_round_id=f"rnd-rep-bet-{uuid.uuid4().hex[:6]}",
            game_slug="super-ace",
        )
        await apply_game_credit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("650.00"),
            idempotency_key=f"tx-rep-win-{uuid.uuid4().hex[:8]}",
            provider_round_id=f"rnd-rep-win-{uuid.uuid4().hex[:6]}",
            game_slug="super-ace",
        )

    rep = await client.get("/api/v1/profile/personal-report?range=today", headers=headers)
    assert rep.status_code == 200
    body = rep.json()
    assert body["hasData"] is True
    assert body["depositBDT"] == 1000.0
    assert body["validBetBDT"] == 400.0
    assert body["winBDT"] == 650.0
    assert body["netProfitBDT"] == 250.0
    assert len(body["dailyRows"]) == 1

    today_tx = await client.get("/api/v1/wallet/transactions?range=today", headers=headers)
    assert today_tx.status_code == 200
    assert today_tx.json()["total"] == 3

    yday_tx = await client.get("/api/v1/wallet/transactions?range=yesterday", headers=headers)
    assert yday_tx.status_code == 200
    assert yday_tx.json()["total"] == 0


@pytest.mark.asyncio
async def test_5_rebate_calculation_and_claim_lifecycle(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    test_redis: RedisClient,
) -> None:
    async with db_session_factory() as session:
        for g in SEED_GAMES[:5]:
            existing = await session.scalar(select(Game.id).where(Game.slug == g["slug"]))
            if existing is None:
                session.add(Game(**g))
        await session.commit()

    user_id, headers, _ = await _register(client, "01712340006")

    initial = (await client.get("/api/v1/rewards/rebate", headers=headers)).json()
    assert initial["totalBDT"] == 0.0
    assert initial["canClaim"] is False
    assert initial["timezoneLabel"] == "GMT + 6"

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "5000.00", "method": "bkash", "accountRef": "01712340006"},
        headers=headers,
    )

    async with db_session_factory() as session:
        # super-ace is slots (2000 * 0.5% = 10.00), aviator is crash->poker (1000 * 0.5% = 5.00)
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("2000.00"),
            idempotency_key=f"tx-reb-slot-{uuid.uuid4().hex[:8]}",
            provider_round_id=f"rnd-reb-slot-{uuid.uuid4().hex[:6]}",
            game_slug="super-ace",
        )
        await apply_game_debit(
            session,
            test_redis,
            user_id=user_id,
            amount_bdt=Decimal("1000.00"),
            idempotency_key=f"tx-reb-poker-{uuid.uuid4().hex[:8]}",
            provider_round_id=f"rnd-reb-poker-{uuid.uuid4().hex[:6]}",
            game_slug="aviator",
        )

    ready = (await client.get("/api/v1/rewards/rebate", headers=headers)).json()
    assert ready["slotBDT"] == 10.0
    assert ready["pokerBDT"] == 5.0
    assert ready["totalBDT"] == 15.0
    assert ready["canClaim"] is True

    claim_resp = await client.post("/api/v1/rewards/rebate/claim", headers=headers)
    assert claim_resp.status_code == 200, claim_resp.text
    c_body = claim_resp.json()
    assert c_body["claimedBDT"] == 15.0
    assert c_body["balance"]["availableBDT"] == 2015.0
    assert c_body["summary"]["canClaim"] is False
    assert c_body["summary"]["totalBDT"] == 0.0
    assert len(c_body["summary"]["history"]) == 1

    # Immediate second claim fails cleanly
    second_claim = await client.post("/api/v1/rewards/rebate/claim", headers=headers)
    assert second_claim.status_code == 400


@pytest.mark.asyncio
async def test_6_enriched_referral_summary(
    client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    inv_id, inv_headers, inv_user = await _register(client, "01712340007")
    _, friend_headers, _ = await _register(
        client,
        "01712340008",
        referral_code=inv_user["referralCode"],
    )

    await client.post(
        "/api/v1/wallet/deposit",
        json={"amountBDT": "500.00", "method": "bkash", "accountRef": "01712340008"},
        headers=friend_headers,
    )

    async with db_session_factory() as session:
        session.add(
            Transaction(
                id=uuid.uuid4(),
                user_id=inv_id,
                type=TransactionType.BONUS,
                amount_bdt=Decimal("100.00"),
                balance_before_bdt=Decimal("0.00"),
                balance_after_bdt=Decimal("100.00"),
                status=TransactionStatus.COMPLETED,
                reference=f"BN-REF-{uuid.uuid4().hex[:6].upper()}",
                note="Referral invitation reward",
                created_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()

    res = await client.get("/api/v1/referral/me", headers=inv_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["todayIncomeBDT"] == 100.0
    assert body["totalBonusEarnedBDT"] == 100.0
    assert body["totalReferredCount"] == 1
    assert body["referrals"][0]["totalDepositBDT"] == 500.0
    assert len(body["agencyTiers"]) == 6
    assert body["agencyTiers"][0]["vipLevel"] == "VIP0"
    assert len(body["payoutRecords"]) == 1
    assert len(body["leaderboard"]) == 3
    assert len(body["recentRewards"]) >= 1
