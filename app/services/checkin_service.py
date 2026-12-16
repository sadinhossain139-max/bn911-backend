from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import secrets
import uuid

from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import RedisClient, RedisKeys
from app.models import (
    DailyCheckIn,
    Notification,
    NotificationCategory,
    Transaction,
    TransactionStatus,
    TransactionType,
    Wallet,
)
from app.schemas.checkin import (
    CheckInDayStatus,
    CheckInDayTier,
    DailyCheckInClaimResponse,
    DailyCheckInStatusResponse,
)
from app.services.wallet_service import _serialize_balance

BD_TZ = timezone(timedelta(hours=6))
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")


@dataclass(frozen=True)
class CheckInTierConfig:
    day: int
    label: str
    reward_bdt: Decimal
    min_deposit_bdt: Decimal
    min_wager_bdt: Decimal
    requirement_text: str


CHECKIN_SCHEDULE: tuple[CheckInTierConfig, ...] = (
    CheckInTierConfig(
        day=1,
        label="Day 1",
        reward_bdt=Decimal("5.00"),
        min_deposit_bdt=Decimal("100.00"),
        min_wager_bdt=Decimal("0.00"),
        requirement_text="আজকে অন্তত ৳১০০ সম্পন্ন ডিপোজিট করুন",
    ),
    CheckInTierConfig(
        day=2,
        label="Day 2",
        reward_bdt=Decimal("10.00"),
        min_deposit_bdt=Decimal("150.00"),
        min_wager_bdt=Decimal("200.00"),
        requirement_text="আজকে অন্তত ৳১৫০ ডিপোজিট ও ৳২০০ ওয়েজার করুন",
    ),
    CheckInTierConfig(
        day=3,
        label="Day 3",
        reward_bdt=Decimal("20.00"),
        min_deposit_bdt=Decimal("200.00"),
        min_wager_bdt=Decimal("400.00"),
        requirement_text="আজকে অন্তত ৳২০০ ডিপোজিট ও ৳৪০০ ওয়েজার করুন",
    ),
    CheckInTierConfig(
        day=4,
        label="Day 4",
        reward_bdt=Decimal("30.00"),
        min_deposit_bdt=Decimal("300.00"),
        min_wager_bdt=Decimal("600.00"),
        requirement_text="আজকে অন্তত ৳৩০০ ডিপোজিট ও ৳৬০০ ওয়েজার করুন",
    ),
    CheckInTierConfig(
        day=5,
        label="Day 5",
        reward_bdt=Decimal("50.00"),
        min_deposit_bdt=Decimal("500.00"),
        min_wager_bdt=Decimal("1000.00"),
        requirement_text="আজকে অন্তত ৳৫০০ ডিপোজিট ও ৳১,০০০ ওয়েজার করুন",
    ),
    CheckInTierConfig(
        day=6,
        label="Day 6",
        reward_bdt=Decimal("80.00"),
        min_deposit_bdt=Decimal("800.00"),
        min_wager_bdt=Decimal("1500.00"),
        requirement_text="আজকে অন্তত ৳৮০০ ডিপোজিট ও ৳১,৫০০ ওয়েজার করুন",
    ),
    CheckInTierConfig(
        day=7,
        label="Day 7",
        reward_bdt=Decimal("150.00"),
        min_deposit_bdt=Decimal("1000.00"),
        min_wager_bdt=Decimal("2500.00"),
        requirement_text="মেগা ডে ৭! আজকে ৳১,০০০ ডিপোজিট ও ৳২,৫০০ ওয়েজার করুন",
    ),
)


def _q(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_bdt_int(value: Decimal) -> str:
    q = _q(value)
    if q == q.to_integral_value():
        return f"৳{int(q):,}"
    return f"৳{q:,.2f}"


def _generate_checkin_reference() -> str:
    return f"BN-CHK-{secrets.token_hex(4).upper()}"


async def _get_today_activity_bdt(
    db: AsyncSession,
    user_id: uuid.UUID,
    today_bd: date,
) -> tuple[Decimal, Decimal]:
    """Compute completed deposits and wagers placed during today's BD calendar date."""
    bd_midnight_utc = datetime(
        today_bd.year, today_bd.month, today_bd.day, tzinfo=BD_TZ
    ).astimezone(timezone.utc)
    filter_floor = bd_midnight_utc - timedelta(days=1)

    bind = db.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
    sql_floor = filter_floor.replace(tzinfo=None) if dialect_name == "sqlite" else filter_floor

    rows = (
        await db.execute(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.status == TransactionStatus.COMPLETED,
                Transaction.type.in_((TransactionType.DEPOSIT, TransactionType.BET)),
                Transaction.created_at >= sql_floor,
            )
        )
    ).scalars().all()

    deposit_total = ZERO_BDT
    wager_total = ZERO_BDT
    for tx in rows:
        tx_bd_date = _ensure_utc(tx.created_at).astimezone(BD_TZ).date()
        if tx_bd_date != today_bd:
            continue
        amt = _q(Decimal(tx.amount_bdt))
        if tx.type == TransactionType.DEPOSIT:
            deposit_total += amt
        elif tx.type == TransactionType.BET:
            wager_total += amt

    return _q(deposit_total), _q(wager_total)


async def get_daily_checkin_status(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    now_utc: datetime | None = None,
) -> DailyCheckInStatusResponse:
    effective_now = _ensure_utc(now_utc) if now_utc else _utc_now()
    today_bd = effective_now.astimezone(BD_TZ).date()
    yesterday_bd = today_bd - timedelta(days=1)

    recent_checkins = (
        await db.execute(
            select(DailyCheckIn)
            .where(DailyCheckIn.user_id == user_id)
            .order_by(desc(DailyCheckIn.checkin_date))
            .limit(14)
        )
    ).scalars().all()

    checked_in_today = False
    streak_reset_notice = False
    current_streak = 0
    next_day = 1
    claimed_cycle_map: dict[int, datetime] = {}

    if recent_checkins:
        latest = recent_checkins[0]
        if latest.checkin_date == today_bd:
            checked_in_today = True
            current_streak = latest.streak_day
            next_day = (latest.streak_day % 7) + 1
            cycle_start = today_bd - timedelta(days=latest.streak_day - 1)
            for row in recent_checkins:
                if row.checkin_date >= cycle_start:
                    claimed_cycle_map[row.streak_day] = _ensure_utc(row.created_at)
        elif latest.checkin_date == yesterday_bd:
            if latest.streak_day < 7:
                current_streak = latest.streak_day
                next_day = latest.streak_day + 1
                cycle_start = yesterday_bd - timedelta(days=latest.streak_day - 1)
                for row in recent_checkins:
                    if row.checkin_date >= cycle_start:
                        claimed_cycle_map[row.streak_day] = _ensure_utc(row.created_at)
            else:
                # Completed a full 7-day cycle yesterday; start fresh on Day 1 today
                current_streak = 0
                next_day = 1
        else:
            streak_reset_notice = True
            current_streak = 0
            next_day = 1

    today_deposit, today_wager = await _get_today_activity_bdt(db, user_id, today_bd)

    active_tier = CHECKIN_SCHEDULE[next_day - 1]
    req_deposit = active_tier.min_deposit_bdt
    req_wager = active_tier.min_wager_bdt

    deposit_remaining = _q(max(ZERO_BDT, req_deposit - today_deposit))
    wager_remaining = _q(max(ZERO_BDT, req_wager - today_wager))

    blocking_reason: str | None = None
    can_check_in_today = False

    if checked_in_today:
        blocking_reason = "আজকের ডেইলি সাইন-ইন ইতিমধ্যে সম্পন্ন হয়েছে। আগামীকাল আবার আসুন।"
    elif deposit_remaining > ZERO_BDT:
        blocking_reason = (
            f"Day {next_day} সাইন-ইনের জন্য আজকে অন্তত {_format_bdt_int(req_deposit)} সম্পন্ন ডিপোজিট প্রয়োজন "
            f"(বর্তমান: {_format_bdt_int(today_deposit)}, বাকি: {_format_bdt_int(deposit_remaining)})।"
        )
    elif wager_remaining > ZERO_BDT:
        blocking_reason = (
            f"Day {next_day} সাইন-ইনের জন্য আজকে অন্তত {_format_bdt_int(req_wager)} বেট/ওয়েজার প্রয়োজন "
            f"(বর্তমান: {_format_bdt_int(today_wager)}, বাকি: {_format_bdt_int(wager_remaining)})।"
        )
    else:
        can_check_in_today = True

    days: list[CheckInDayTier] = []
    for tier in CHECKIN_SCHEDULE:
        claimed_at = claimed_cycle_map.get(tier.day)
        day_status: CheckInDayStatus
        if claimed_at is not None:
            day_status = "claimed"
        elif not checked_in_today and tier.day == next_day:
            day_status = "claimable" if can_check_in_today else "incomplete"
        else:
            day_status = "locked"

        days.append(
            CheckInDayTier(
                day=tier.day,
                label=tier.label,
                rewardBDT=float(tier.reward_bdt),
                minDepositBDT=float(tier.min_deposit_bdt),
                minWagerBDT=float(tier.min_wager_bdt),
                requirementText=tier.requirement_text,
                status=day_status,
                claimedAt=claimed_at,
            )
        )

    return DailyCheckInStatusResponse(
        todayDate=today_bd.isoformat(),
        currentStreak=current_streak,
        nextDay=next_day,
        checkedInToday=checked_in_today,
        canCheckInToday=can_check_in_today,
        streakResetNotice=streak_reset_notice,
        todayDepositBDT=float(today_deposit),
        todayWagerBDT=float(today_wager),
        requiredDepositBDT=float(req_deposit),
        requiredWagerBDT=float(req_wager),
        depositRemainingBDT=float(deposit_remaining),
        wagerRemainingBDT=float(wager_remaining),
        blockingReason=blocking_reason,
        days=days,
    )


async def claim_daily_checkin(
    db: AsyncSession,
    redis: RedisClient,
    user_id: uuid.UUID,
    *,
    now_utc: datetime | None = None,
) -> DailyCheckInClaimResponse:
    effective_now = _ensure_utc(now_utc) if now_utc else _utc_now()
    today_bd = effective_now.astimezone(BD_TZ).date()

    current_status = await get_daily_checkin_status(db, user_id, now_utc=effective_now)
    if current_status.checkedInToday:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="আজকের ডেইলি সাইন-ইন ইতিমধ্যে সম্পন্ন হয়েছে। আগামীকাল আবার চেষ্টা করুন।",
        )
    if not current_status.canCheckInToday:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=current_status.blockingReason
            or "আজকের ডেইলি সাইন-ইনের শর্ত এখনো পূরণ হয়নি।",
        )

    target_day = current_status.nextDay
    tier = CHECKIN_SCHEDULE[target_day - 1]
    reward_bdt = tier.reward_bdt

    wallet = await db.scalar(
        select(Wallet).where(Wallet.user_id == user_id).with_for_update()
    )
    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player wallet not found.",
        )

    before_bdt = _q(Decimal(wallet.available_bdt))
    after_bdt = _q(before_bdt + reward_bdt)
    wallet.available_bdt = after_bdt

    bonus_tx = Transaction(
        user_id=user_id,
        type=TransactionType.BONUS,
        method=None,
        amount_bdt=reward_bdt,
        balance_before_bdt=before_bdt,
        balance_after_bdt=after_bdt,
        status=TransactionStatus.COMPLETED,
        reference=_generate_checkin_reference(),
        note=f"Daily Sign-In Day {target_day} Reward",
    )
    db.add(bonus_tx)
    await db.flush()

    checkin_row = DailyCheckIn(
        user_id=user_id,
        checkin_date=today_bd,
        streak_day=target_day,
        reward_bdt=reward_bdt,
        deposit_bdt_at_claim=Decimal(str(current_status.todayDepositBDT)).quantize(TWO_PLACES),
        wager_bdt_at_claim=Decimal(str(current_status.todayWagerBDT)).quantize(TWO_PLACES),
        transaction_id=bonus_tx.id,
    )
    db.add(checkin_row)

    notif = Notification(
        user_id=user_id,
        title=f"ডেইলি সাইন-ইন Day {target_day} বোনাস!",
        message=f"অভিনন্দন! আপনার অ্যাকাউন্টে {_format_bdt_int(reward_bdt)} ডেইলি সাইন-ইন বোনাস যোগ হয়েছে।",
        category=NotificationCategory.PROMO,
        is_read=False,
    )
    db.add(notif)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="আজকের ডেইলি সাইন-ইন ইতিমধ্যে সম্পন্ন হয়েছে।",
        ) from exc

    await db.refresh(wallet)
    await redis.delete(RedisKeys.balance(str(user_id)))

    updated_status = await get_daily_checkin_status(db, user_id, now_utc=effective_now)
    return DailyCheckInClaimResponse(
        claimedDay=target_day,
        rewardBDT=float(reward_bdt),
        message=f"Day {target_day} সাইন-ইন সফল! আপনার ওয়ালেটে {_format_bdt_int(reward_bdt)} বোনাস যোগ হয়েছে।",
        balance=_serialize_balance(wallet),
        status=updated_status,
    )
