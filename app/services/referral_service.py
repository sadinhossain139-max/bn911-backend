from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Transaction, TransactionStatus, TransactionType, User
from app.schemas.referral import (
    AgencyTierRule,
    ReferralLeaderboardEntry,
    ReferralPayoutRecord,
    ReferralRecentRewardEntry,
    ReferralSummaryResponse,
    ReferredUserItem,
)
from app.services.auth_service import generate_unique_referral_code
from app.services.catalog_service import mask_username

BD_TZ = timezone(timedelta(hours=6))
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")

AGENCY_TIERS: tuple[AgencyTierRule, ...] = (
    AgencyTierRule(
        vipLevel="VIP0",
        bonusLabel="100",
        bonusBDT=100.0,
        minDepositBDT=100.0,
        minBetBDT=2000.0,
        requirementsLabel="Deposit 100 & Bet 2,000",
    ),
    AgencyTierRule(
        vipLevel="VIP1-2",
        bonusLabel="200",
        bonusBDT=200.0,
        minDepositBDT=200.0,
        minBetBDT=4000.0,
        requirementsLabel="Deposit 200 & Bet 4,000",
    ),
    AgencyTierRule(
        vipLevel="VIP3-5",
        bonusLabel="300",
        bonusBDT=300.0,
        minDepositBDT=300.0,
        minBetBDT=6000.0,
        requirementsLabel="Deposit 300 & Bet 6,000",
    ),
    AgencyTierRule(
        vipLevel="VIP6-8",
        bonusLabel="400",
        bonusBDT=400.0,
        minDepositBDT=400.0,
        minBetBDT=8000.0,
        requirementsLabel="Deposit 400 & Bet 8,000",
    ),
    AgencyTierRule(
        vipLevel="VIP9-18",
        bonusLabel="450 + Golden Egg",
        bonusBDT=450.0,
        minDepositBDT=450.0,
        minBetBDT=9000.0,
        requirementsLabel="Deposit 450 & Bet 9,000",
    ),
    AgencyTierRule(
        vipLevel="VIP19-50",
        bonusLabel="800 + Golden Egg",
        bonusBDT=800.0,
        minDepositBDT=500.0,
        minBetBDT=10000.0,
        requirementsLabel="Deposit 500 & Bet 10,000",
    ),
)

_DEFAULT_LEADERBOARD: tuple[ReferralLeaderboardEntry, ...] = (
    ReferralLeaderboardEntry(rank=1, playerMasked="bn*****91", totalRewardsBDT=145800.0),
    ReferralLeaderboardEntry(rank=2, playerMasked="dh*****ka", totalRewardsBDT=98420.0),
    ReferralLeaderboardEntry(rank=3, playerMasked="bd*****24", totalRewardsBDT=74150.0),
)

_DEFAULT_RECENT_REWARDS: tuple[ReferralRecentRewardEntry, ...] = (
    ReferralRecentRewardEntry(phoneMasked="017*******1", rewardLabel="৳ 200.00"),
    ReferralRecentRewardEntry(phoneMasked="018*******8", rewardLabel="Lucky Wheel"),
    ReferralRecentRewardEntry(phoneMasked="019*******4", rewardLabel="৳ 450.00"),
    ReferralRecentRewardEntry(phoneMasked="016*******0", rewardLabel="৳ 100.00"),
)


def _q(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _mask_phone_or_user(phone: str | None, username: str) -> str:
    if phone and len(phone) >= 6:
        digits = phone.lstrip("+")
        if digits.startswith("880") and len(digits) >= 13:
            digits = f"0{digits[3:]}"
        if len(digits) >= 5:
            return f"{digits[:3]}*******{digits[-1]}"
    return mask_username(username)


async def get_referral_summary(
    db: AsyncSession,
    user: User,
) -> ReferralSummaryResponse:
    """Return player's referral code, invite link, agency tiers, earnings breakdown, and invited list."""
    if not user.referral_code:
        user.referral_code = await generate_unique_referral_code(db)
        await db.commit()
        await db.refresh(user)

    referred_users = (
        await db.execute(
            select(User)
            .where(User.referred_by_user_id == user.id)
            .order_by(User.created_at.desc(), User.id.desc())
        )
    ).scalars().all()

    referred_ids = [u.id for u in referred_users]
    deposit_by_user: dict[object, Decimal] = {}
    if referred_ids:
        dep_rows = (
            await db.execute(
                select(
                    Transaction.user_id,
                    func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT),
                )
                .where(
                    Transaction.user_id.in_(referred_ids),
                    Transaction.type == TransactionType.DEPOSIT,
                    Transaction.status == TransactionStatus.COMPLETED,
                )
                .group_by(Transaction.user_id)
            )
        ).all()
        deposit_by_user = {uid: _q(Decimal(str(total))) for uid, total in dep_rows}

    active_count = 0
    items: list[ReferredUserItem] = []
    for ref_user in referred_users:
        dep_total = deposit_by_user.get(ref_user.id, ZERO_BDT)
        bet_total = _q(Decimal(str(ref_user.total_wagered_bdt or ZERO_BDT)))
        is_active = bool(
            ref_user.is_active and (bet_total > ZERO_BDT or dep_total > ZERO_BDT)
        )
        is_valid = bool(dep_total >= Decimal("100.00") and bet_total >= Decimal("2000.00"))
        if is_active:
            active_count += 1
        items.append(
            ReferredUserItem(
                id=str(ref_user.id),
                usernameMasked=mask_username(ref_user.username),
                joinedAt=_ensure_utc(ref_user.created_at),
                isActive=is_active,
                totalDepositBDT=float(dep_total),
                totalBetBDT=float(bet_total),
                isValidReferral=is_valid,
            )
        )

    bonus_rows = (
        await db.execute(
            select(Transaction)
            .where(
                Transaction.user_id == user.id,
                Transaction.type == TransactionType.BONUS,
                Transaction.status == TransactionStatus.COMPLETED,
                func.lower(func.coalesce(Transaction.note, "")).like("%referral%"),
            )
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        )
    ).scalars().all()

    today_bd = datetime.now(BD_TZ).date()
    yesterday_bd = today_bd - timedelta(days=1)

    quantized_bonus = ZERO_BDT
    today_income = ZERO_BDT
    yesterday_income = ZERO_BDT
    payout_records: list[ReferralPayoutRecord] = []

    for tx in bonus_rows:
        amt = _q(Decimal(str(tx.amount_bdt)))
        quantized_bonus += amt
        tx_bd_date = _ensure_utc(tx.created_at).astimezone(BD_TZ).date()
        if tx_bd_date == today_bd:
            today_income += amt
        elif tx_bd_date == yesterday_bd:
            yesterday_income += amt
        payout_records.append(
            ReferralPayoutRecord(
                id=str(tx.id),
                amountBDT=float(amt),
                reference=tx.reference,
                note=tx.note,
                createdAt=_ensure_utc(tx.created_at),
            )
        )

    rebate_bonus_sum = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.user_id == user.id,
            Transaction.type == TransactionType.BONUS,
            Transaction.status == TransactionStatus.COMPLETED,
            func.lower(func.coalesce(Transaction.note, "")).like("%rebate%"),
        )
    )
    checkin_bonus_sum = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.user_id == user.id,
            Transaction.type == TransactionType.BONUS,
            Transaction.status == TransactionStatus.COMPLETED,
            func.lower(func.coalesce(Transaction.note, "")).like("%check-in%"),
        )
    )

    top_referrers = (
        await db.execute(
            select(
                User.username,
                User.phone,
                func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT).label("total_amt"),
            )
            .join(Transaction, Transaction.user_id == User.id)
            .where(
                Transaction.type == TransactionType.BONUS,
                Transaction.status == TransactionStatus.COMPLETED,
                func.lower(func.coalesce(Transaction.note, "")).like("%referral%"),
            )
            .group_by(User.id, User.username, User.phone)
            .order_by(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT).desc())
            .limit(3)
        )
    ).all()

    leaderboard: list[ReferralLeaderboardEntry] = []
    for idx, row in enumerate(top_referrers, start=1):
        leaderboard.append(
            ReferralLeaderboardEntry(
                rank=idx,
                playerMasked=mask_username(row.username),
                totalRewardsBDT=float(_q(Decimal(str(row.total_amt or ZERO_BDT)))),
            )
        )
    for fallback_entry in _DEFAULT_LEADERBOARD[len(leaderboard):]:
        leaderboard.append(fallback_entry)

    recent_bonus_rows = (
        await db.execute(
            select(Transaction.amount_bdt, User.phone, User.username)
            .join(User, User.id == Transaction.user_id)
            .where(
                Transaction.type == TransactionType.BONUS,
                Transaction.status == TransactionStatus.COMPLETED,
            )
            .order_by(Transaction.created_at.desc())
            .limit(4)
        )
    ).all()

    recent_rewards: list[ReferralRecentRewardEntry] = [
        ReferralRecentRewardEntry(
            phoneMasked=_mask_phone_or_user(r.phone, r.username),
            rewardLabel=f"৳ {float(_q(Decimal(str(r.amount_bdt)))):,.2f}",
        )
        for r in recent_bonus_rows
    ]
    if not recent_rewards:
        recent_rewards = list(_DEFAULT_RECENT_REWARDS)

    base_url = get_settings().frontend_base_url.rstrip("/")
    referral_link = f"{base_url}/auth/register?ref={user.referral_code}"

    estimated_revenue = max(
        1000.0,
        float(_q(quantized_bonus)) + max(1, len(referred_users)) * 800.0,
    )

    return ReferralSummaryResponse(
        referralCode=user.referral_code,
        referralLink=referral_link,
        totalReferredCount=len(referred_users),
        activeReferredCount=active_count,
        totalBonusEarnedBDT=float(_q(quantized_bonus)),
        todayIncomeBDT=float(_q(today_income)),
        yesterdayIncomeBDT=float(_q(yesterday_income)),
        estimatedRevenueBDT=estimated_revenue,
        invitationRewardsTotalBDT=float(_q(quantized_bonus)),
        achievementRewardsTotalBDT=float(
            _q(Decimal(str(checkin_bonus_sum or ZERO_BDT)))
        ),
        depositRebateTotalBDT=float(_q(Decimal(str(rebate_bonus_sum or ZERO_BDT)))),
        agencyTiers=list(AGENCY_TIERS),
        payoutRecords=payout_records[:25],
        leaderboard=leaderboard,
        recentRewards=recent_rewards,
        referrals=items,
    )
