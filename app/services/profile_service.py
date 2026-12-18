from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hmac
import math
import secrets
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.core.security import hash_password, normalize_bd_phone, verify_password
from app.models import (
    Notification,
    NotificationCategory,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
)
from app.schemas.auth import UserProfileResponse
from app.schemas.profile import (
    BetHistoryItemResponse,
    BetHistoryResponse,
    ChangeLoginPasswordRequest,
    ChangeLoginPasswordResponse,
    PersonalReportDailyRow,
    PersonalReportResponse,
    SetWithdrawPasswordRequest,
    SetWithdrawPasswordResponse,
    UpdateProfileRequest,
    VerificationConfirmRequest,
    VerificationSendRequest,
    VerificationSendResponse,
)
from app.services.auth_service import build_user_profile
from app.services.email_service import send_otp_email
from app.services.otp_service import issue_otp, verify_and_consume_otp

BD_TZ = timezone(timedelta(hours=6))
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")
VERIFY_CODE_TTL_SECONDS = 300
GAMING_TX_TYPES: tuple[TransactionType, ...] = (
    TransactionType.BET,
    TransactionType.WIN,
    TransactionType.ROLLBACK,
)


def _quantize_bdt(value: object) -> Decimal:
    return Decimal(str(value if value is not None else "0.00")).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _mask_target(channel: Literal["phone", "email"], target: str) -> str:
    if channel == "email" and "@" in target:
        local, domain = target.split("@", 1)
        prefix = local[:2] if len(local) >= 2 else local[:1]
        return f"{prefix}***@{domain}"
    cleaned = target.strip()
    if len(cleaned) >= 6:
        return f"{cleaned[:4]}****{cleaned[-2:]}"
    return "***"


async def update_my_profile(
    db: AsyncSession,
    user: User,
    payload: UpdateProfileRequest,
) -> UserProfileResponse:
    """Update authenticated player's My Account fields, uniqueness-checked email/phone, and social contacts."""
    fields_set = payload.model_fields_set

    if "email" in fields_set:
        if payload.email is not None and payload.email.lower() != (user.email or "").lower():
            existing_email = await db.scalar(
                select(User.id).where(
                    func.lower(User.email) == payload.email.lower(),
                    User.id != user.id,
                )
            )
            if existing_email is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Email address is already registered.",
                )
            user.email = payload.email
            user.email_verified = False

    if "phone" in fields_set and payload.phone is not None:
        local_phone = f"0{payload.phone[4:]}"
        if payload.phone != user.phone and local_phone != user.phone:
            existing_phone = await db.scalar(
                select(User.id).where(
                    User.phone.in_([payload.phone, local_phone]),
                    User.id != user.id,
                )
            )
            if existing_phone is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Mobile number is already registered.",
                )
            user.phone = payload.phone
            user.phone_verified = False

    if "display_name" in fields_set and payload.display_name is not None:
        user.display_name = payload.display_name
    if "withdrawer_name" in fields_set:
        user.withdrawer_name = payload.withdrawer_name
    if "facebook_id" in fields_set:
        user.facebook_id = payload.facebook_id
    if "google_account" in fields_set:
        user.google_account = payload.google_account
    if "whatsapp_number" in fields_set:
        user.whatsapp_number = payload.whatsapp_number

    user.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)
    return await build_user_profile(db, user)


async def set_withdraw_password(
    db: AsyncSession,
    user: User,
    payload: SetWithdrawPasswordRequest,
) -> SetWithdrawPasswordResponse:
    """Set first-time withdrawal password or update it after verifying currentPassword."""
    if user.withdraw_password_hash is not None:
        if not payload.current_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current withdrawal password is required.",
            )
        if not verify_password(payload.current_password, user.withdraw_password_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current withdrawal password is incorrect.",
            )

    now = datetime.now(timezone.utc)
    user.withdraw_password_hash = hash_password(payload.new_password)
    user.updated_at = now

    notification = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        title="উত্তোলন পাসওয়ার্ড আপডেট হয়েছে",
        message="আপনার উত্তোলন পাসওয়ার্ড নিরাপদে সংরক্ষণ করা হয়েছে।",
        category=NotificationCategory.SYSTEM,
        is_read=False,
        created_at=now,
    )
    db.add(notification)
    await db.commit()
    await db.refresh(user)

    return SetWithdrawPasswordResponse(
        has_withdraw_password=True,
        message="Withdrawal password saved successfully.",
    )


async def change_login_password(
    db: AsyncSession,
    user: User,
    payload: ChangeLoginPasswordRequest,
) -> ChangeLoginPasswordResponse:
    """Verify current login password and update to a new hashed password."""
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="বর্তমান লগইন পাসওয়ার্ড সঠিক নয়।",
        )

    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(payload.new_password)
    user.updated_at = now

    notification = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        title="লগইন পাসওয়ার্ড পরিবর্তন হয়েছে",
        message="আপনার BN911 অ্যাকাউন্টের লগইন পাসওয়ার্ড সফলভাবে আপডেট করা হয়েছে।",
        category=NotificationCategory.SYSTEM,
        is_read=False,
        created_at=now,
    )
    db.add(notification)
    await db.commit()
    await db.refresh(user)

    return ChangeLoginPasswordResponse(message="লগইন পাসওয়ার্ড সফলভাবে পরিবর্তন হয়েছে।")


async def send_verification_code(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
    payload: VerificationSendRequest,
) -> VerificationSendResponse:
    """Generate a hashed 6-digit OTP stored in Redis with cooldown, delivering email OTPs via Resend.com."""
    channel = payload.channel
    resolved_target: str
    if channel == "phone":
        raw_phone = payload.target or user.phone
        if not raw_phone:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter a valid Bangladesh mobile number first.",
            )
        try:
            resolved_target = normalize_bd_phone(raw_phone)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        local_phone = f"0{resolved_target[4:]}"
        dup = await db.scalar(
            select(User.id).where(
                User.phone.in_([resolved_target, local_phone]),
                User.id != user.id,
            )
        )
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Mobile number is already registered to another account.",
            )
    else:
        raw_email = (payload.target or user.email or "").strip().lower()
        if not raw_email or "@" not in raw_email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter a valid email address first.",
            )
        dup = await db.scalar(
            select(User.id).where(
                func.lower(User.email) == raw_email,
                User.id != user.id,
            )
        )
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email address is already registered to another account.",
            )
        resolved_target = raw_email

    otp_key = RedisKeys.verification(str(user.id), channel)
    cooldown_key = RedisKeys.verification_cooldown(str(user.id), channel)
    code, ttl_seconds, cooldown_seconds = await issue_otp(
        redis,
        otp_key=otp_key,
        cooldown_key=cooldown_key,
        extra_payload={"target": resolved_target},
    )

    settings = get_settings()
    masked = _mask_target(channel, resolved_target)
    delivered_via: Literal["resend", "internal"] = "internal"

    if channel == "email":
        try:
            sent_via_resend = await send_otp_email(
                resolved_target,
                code,
                purpose="email_verify",
                expires_minutes=max(1, ttl_seconds // 60),
            )
        except HTTPException:
            await redis.delete(otp_key, cooldown_key)
            raise

        if sent_via_resend:
            delivered_via = "resend"
            message = f"A 6-digit verification code has been emailed to {masked}."
            dev_code = None
        else:
            now = datetime.now(timezone.utc)
            db.add(
                Notification(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    title="BN911 Email Verification Code",
                    message=f"Your email verification OTP code is: {code} (valid for {max(1, ttl_seconds // 60)} minutes).",
                    category=NotificationCategory.SYSTEM,
                    is_read=False,
                    created_at=now,
                )
            )
            await db.commit()
            message = f"Verification code prepared for {masked}."
            dev_code = code if settings.app_env != "production" else None
    else:
        now = datetime.now(timezone.utc)
        db.add(
            Notification(
                id=uuid.uuid4(),
                user_id=user.id,
                title="BN911 Mobile Verification Code",
                message=f"Your mobile verification OTP code is: {code} (valid for {max(1, ttl_seconds // 60)} minutes).",
                category=NotificationCategory.SYSTEM,
                is_read=False,
                created_at=now,
            )
        )
        await db.commit()
        message = f"Mobile verification code ({masked}) sent to your Internal Messages."
        dev_code = code if settings.app_env != "production" else None

    return VerificationSendResponse(
        channel=channel,
        targetMasked=masked,
        expiresInSeconds=ttl_seconds,
        resendCooldownSeconds=cooldown_seconds,
        deliveredVia=delivered_via,
        message=message,
        devCode=dev_code,
    )


async def confirm_verification_code(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
    payload: VerificationConfirmRequest,
) -> UserProfileResponse:
    """Validate and consume single-use hashed verification OTP from Redis and mark phone/email verified."""
    otp_key = RedisKeys.verification(str(user.id), payload.channel)
    cooldown_key = RedisKeys.verification_cooldown(str(user.id), payload.channel)
    stored = await verify_and_consume_otp(
        redis,
        otp_key=otp_key,
        cooldown_key=cooldown_key,
        submitted_code=payload.code,
    )

    target = str(stored.get("target") or "").strip()
    if payload.channel == "phone":
        if target:
            local_phone = f"0{target[4:]}" if target.startswith("+880") else target
            dup = await db.scalar(
                select(User.id).where(
                    User.phone.in_([target, local_phone]),
                    User.id != user.id,
                )
            )
            if dup is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Mobile number is already registered.",
                )
            user.phone = target
        user.phone_verified = True
    else:
        if target:
            dup = await db.scalar(
                select(User.id).where(
                    func.lower(User.email) == target.lower(),
                    User.id != user.id,
                )
            )
            if dup is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Email address is already registered.",
                )
            user.email = target.lower()
        user.email_verified = True

    user.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user)
    return await build_user_profile(db, user)


async def get_bet_history(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    tx_type: TransactionType | None = None,
    page: int = 1,
    page_size: int = 15,
) -> BetHistoryResponse:
    """Return paginated gaming ledger (bet, win, rollback) and lifetime BDT totals."""
    safe_page = max(1, page)
    safe_page_size = max(1, min(100, page_size))

    conditions = [Transaction.user_id == user_id]
    if tx_type is not None:
        conditions.append(Transaction.type == tx_type)
    else:
        conditions.append(Transaction.type.in_(GAMING_TX_TYPES))

    total = int(
        await db.scalar(select(func.count(Transaction.id)).where(*conditions)) or 0
    )
    total_pages = max(1, math.ceil(total / safe_page_size))
    clamped_page = min(safe_page, total_pages)
    offset = (clamped_page - 1) * safe_page_size

    rows = (
        await db.execute(
            select(Transaction)
            .where(*conditions)
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
            .offset(offset)
            .limit(safe_page_size)
        )
    ).scalars().all()

    total_bets_count = int(
        await db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.user_id == user_id,
                Transaction.type == TransactionType.BET,
                Transaction.status == TransactionStatus.COMPLETED,
            )
        )
        or 0
    )
    raw_wagered = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), 0)).where(
            Transaction.user_id == user_id,
            Transaction.type == TransactionType.BET,
            Transaction.status == TransactionStatus.COMPLETED,
        )
    )
    raw_won = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), 0)).where(
            Transaction.user_id == user_id,
            Transaction.type == TransactionType.WIN,
            Transaction.status == TransactionStatus.COMPLETED,
        )
    )

    total_wagered_bdt = _quantize_bdt(raw_wagered)
    total_won_bdt = _quantize_bdt(raw_won)

    items = [
        BetHistoryItemResponse(
            id=str(tx.id),
            type=tx.type,
            game_slug=tx.game_slug,
            amountBDT=float(_quantize_bdt(tx.amount_bdt)),
            status=tx.status,
            reference=tx.reference,
            provider_round_id=tx.provider_round_id,
            created_at=tx.created_at,
            note=tx.note,
        )
        for tx in rows
    ]

    return BetHistoryResponse(
        items=items,
        total=total,
        page=clamped_page,
        page_size=safe_page_size,
        total_pages=total_pages,
        total_bets_count=total_bets_count,
        totalWageredBDT=float(total_wagered_bdt),
        totalWonBDT=float(total_won_bdt),
    )


async def get_personal_report(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    range_key: Literal["today", "yesterday", "7d", "custom"] = "today",
    start_date: date | None = None,
    end_date: date | None = None,
) -> PersonalReportResponse:
    """Aggregate player deposit, withdraw, bet, win, bonus, rebate, and net P&L in Asia/Dhaka (UTC+6)."""
    today_bd = datetime.now(BD_TZ).date()
    if start_date is not None and end_date is not None:
        if end_date < start_date:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="endDate must be on or after startDate.",
            )
        effective_start = start_date
        effective_end = end_date
        effective_range: Literal["today", "yesterday", "7d", "custom"] = "custom"
    elif range_key == "yesterday":
        effective_start = today_bd - timedelta(days=1)
        effective_end = effective_start
        effective_range = "yesterday"
    elif range_key == "7d":
        effective_start = today_bd - timedelta(days=6)
        effective_end = today_bd
        effective_range = "7d"
    else:
        effective_start = today_bd
        effective_end = today_bd
        effective_range = "today"

    start_utc = datetime(
        effective_start.year, effective_start.month, effective_start.day, tzinfo=BD_TZ
    ).astimezone(timezone.utc)
    end_utc = datetime(
        effective_end.year, effective_end.month, effective_end.day, tzinfo=BD_TZ
    ).astimezone(timezone.utc) + timedelta(days=1)

    sql_floor = start_utc - timedelta(days=1)
    rows = (
        await db.execute(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.status == TransactionStatus.COMPLETED,
                Transaction.created_at >= sql_floor,
                Transaction.created_at <= end_utc + timedelta(days=1),
            )
        )
    ).scalars().all()

    deposit_bdt = ZERO_BDT
    withdraw_bdt = ZERO_BDT
    valid_bet_bdt = ZERO_BDT
    win_bdt = ZERO_BDT
    bonus_bdt = ZERO_BDT
    rebate_bdt = ZERO_BDT
    tx_count = 0

    buckets: dict[date, dict[str, Decimal]] = {}

    for tx in rows:
        bd_date = _ensure_utc(tx.created_at).astimezone(BD_TZ).date()
        if bd_date < effective_start or bd_date > effective_end:
            continue
        tx_count += 1
        amt = _quantize_bdt(tx.amount_bdt)
        bucket = buckets.setdefault(
            bd_date,
            {
                "deposit": ZERO_BDT,
                "withdraw": ZERO_BDT,
                "bet": ZERO_BDT,
                "win": ZERO_BDT,
                "bonus": ZERO_BDT,
            },
        )
        if tx.type == TransactionType.DEPOSIT:
            deposit_bdt += amt
            bucket["deposit"] += amt
        elif tx.type == TransactionType.WITHDRAW:
            withdraw_bdt += amt
            bucket["withdraw"] += amt
        elif tx.type == TransactionType.BET:
            valid_bet_bdt += amt
            bucket["bet"] += amt
        elif tx.type == TransactionType.WIN:
            win_bdt += amt
            bucket["win"] += amt
        elif tx.type == TransactionType.BONUS:
            bonus_bdt += amt
            bucket["bonus"] += amt
            if "rebate" in (tx.note or "").lower():
                rebate_bdt += amt

    net_profit_bdt = _quantize_bdt(win_bdt + bonus_bdt - valid_bet_bdt)
    daily_rows = [
        PersonalReportDailyRow(
            date=d,
            depositBDT=float(_quantize_bdt(vals["deposit"])),
            withdrawBDT=float(_quantize_bdt(vals["withdraw"])),
            validBetBDT=float(_quantize_bdt(vals["bet"])),
            winBDT=float(_quantize_bdt(vals["win"])),
            bonusBDT=float(_quantize_bdt(vals["bonus"])),
            netProfitBDT=float(
                _quantize_bdt(vals["win"] + vals["bonus"] - vals["bet"])
            ),
        )
        for d, vals in sorted(buckets.items(), reverse=True)
    ]

    return PersonalReportResponse(
        rangeKey=effective_range,
        startDate=effective_start,
        endDate=effective_end,
        timezoneLabel="GMT + 6",
        depositBDT=float(_quantize_bdt(deposit_bdt)),
        withdrawBDT=float(_quantize_bdt(withdraw_bdt)),
        validBetBDT=float(_quantize_bdt(valid_bet_bdt)),
        winBDT=float(_quantize_bdt(win_bdt)),
        bonusBDT=float(_quantize_bdt(bonus_bdt)),
        rebateBDT=float(_quantize_bdt(rebate_bdt)),
        netProfitBDT=float(net_profit_bdt),
        totalTransactionsCount=tx_count,
        hasData=tx_count > 0,
        dailyRows=daily_rows,
    )
