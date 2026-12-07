from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import RedisClient, RedisKeys, redis_client
from app.models import (
    GameSession,
    GameSessionStatus,
    Notification,
    NotificationCategory,
    ResponsibleGamingSetting,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.schemas.responsible_gaming import (
    CoolingOffRequest,
    LimitFieldLiteral,
    PendingLimitChangeResponse,
    ResponsibleGamingSettingsResponse,
    ResponsibleGamingUsageResponse,
    SelfExclusionRequest,
    UpdateLimitsRequest,
)

TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")
LIMIT_INCREASE_COOLDOWN = timedelta(hours=24)

_COOLING_OFF_DELTAS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}

_SELF_EXCLUSION_DELTAS: dict[str, timedelta] = {
    "6m": timedelta(days=180),
    "1y": timedelta(days=365),
    "5y": timedelta(days=1825),
}

# Maps Python/ORM attribute name <-> camelCase API field key
_LIMIT_FIELD_MAP: list[tuple[str, LimitFieldLiteral, str]] = [
    ("daily_deposit_limit_bdt", "dailyDepositLimitBDT", "Daily deposit limit"),
    ("weekly_loss_limit_bdt", "weeklyLossLimitBDT", "Weekly loss limit"),
    ("daily_wager_limit_bdt", "dailyWagerLimitBDT", "Daily wager limit"),
]


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return _ensure_utc(now)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_future(dt: datetime | None, now: datetime) -> bool:
    if dt is None:
        return False
    return _ensure_utc(dt) > now


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _to_optional_float(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(_quantize(value))


def serialize_rg_settings(
    rg: ResponsibleGamingSetting,
    now: datetime | None = None,
) -> ResponsibleGamingSettingsResponse:
    current_time = _utc_now(now)
    pending_list: list[PendingLimitChangeResponse] = []

    raw_pending = rg.pending_limit_changes or {}
    for _, api_field, _ in _LIMIT_FIELD_MAP:
        entry = raw_pending.get(api_field)
        if not isinstance(entry, dict):
            continue
        req_raw = entry.get("requested_value_bdt")
        req_float = float(_quantize(Decimal(str(req_raw)))) if req_raw is not None else None
        effective_at = str(entry.get("effective_at", ""))
        if effective_at:
            pending_list.append(
                PendingLimitChangeResponse(
                    field=api_field,
                    requestedValueBDT=req_float,
                    effectiveAt=effective_at,
                )
            )

    cooling_off_iso = (
        _ensure_utc(rg.cooling_off_until).isoformat()
        if rg.cooling_off_until is not None
        else None
    )
    self_excluded_iso = (
        _ensure_utc(rg.self_excluded_until).isoformat()
        if rg.self_excluded_until is not None
        else None
    )
    is_restricted = _is_future(rg.cooling_off_until, current_time) or _is_future(
        rg.self_excluded_until, current_time
    )

    return ResponsibleGamingSettingsResponse(
        dailyDepositLimitBDT=_to_optional_float(rg.daily_deposit_limit_bdt),
        weeklyLossLimitBDT=_to_optional_float(rg.weekly_loss_limit_bdt),
        dailyWagerLimitBDT=_to_optional_float(rg.daily_wager_limit_bdt),
        sessionReminderMinutes=rg.session_reminder_minutes,
        coolingOffUntil=cooling_off_iso,
        selfExcludedUntil=self_excluded_iso,
        pendingLimitChanges=pending_list,
        isRestricted=is_restricted,
    )


async def get_or_create_rg_settings(
    db: AsyncSession,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> ResponsibleGamingSetting:
    """
    Fetch (or create) ResponsibleGamingSetting and automatically promote any
    24-hour pending limit increases/removals whose effective_at <= now.
    """
    current_time = _utc_now(now)
    rg = await db.scalar(
        select(ResponsibleGamingSetting).where(
            ResponsibleGamingSetting.user_id == user_id
        )
    )
    if rg is None:
        rg = ResponsibleGamingSetting(
            user_id=user_id,
            daily_deposit_limit_bdt=None,
            weekly_loss_limit_bdt=None,
            daily_wager_limit_bdt=None,
            pending_limit_changes=None,
            session_reminder_minutes=60,
            cooling_off_until=None,
            self_excluded_until=None,
            updated_at=current_time,
        )
        db.add(rg)
        await db.commit()
        await db.refresh(rg)
        return rg

    raw_pending = rg.pending_limit_changes
    if isinstance(raw_pending, dict) and raw_pending:
        updated_pending: dict[str, Any] = dict(raw_pending)
        mutated = False

        for attr_name, api_field, _ in _LIMIT_FIELD_MAP:
            entry = updated_pending.get(api_field)
            if not isinstance(entry, dict):
                continue
            effective_raw = entry.get("effective_at")
            if not isinstance(effective_raw, str):
                continue
            try:
                effective_dt = _ensure_utc(datetime.fromisoformat(effective_raw))
            except ValueError:
                continue

            if effective_dt <= current_time:
                req_raw = entry.get("requested_value_bdt")
                new_val = _quantize(Decimal(str(req_raw))) if req_raw is not None else None
                setattr(rg, attr_name, new_val)
                updated_pending.pop(api_field, None)
                mutated = True

        if mutated:
            rg.pending_limit_changes = updated_pending if updated_pending else None
            rg.updated_at = current_time
            await db.commit()
            await db.refresh(rg)

    return rg


async def assert_player_not_restricted(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    action: str = "This action",
    now: datetime | None = None,
) -> ResponsibleGamingSetting:
    """Shared guard rejecting self-excluded or cooling-off players with 403 Forbidden."""
    current_time = _utc_now(now)
    rg = await get_or_create_rg_settings(db, user_id, now=current_time)
    if _is_future(rg.self_excluded_until, current_time):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} is blocked while self-exclusion is active.",
        )
    if _is_future(rg.cooling_off_until, current_time):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} is paused during your active cooling-off period.",
        )
    return rg


async def update_limits(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: UpdateLimitsRequest,
    now: datetime | None = None,
) -> ResponsibleGamingSettingsResponse:
    """
    Asymmetric player-protection limit updates:
    - Setting a new limit or lowering an existing limit takes effect immediately.
    - Increasing or removing an active limit is queued for a 24-hour cooling-off delay.
    """
    current_time = _utc_now(now)
    rg = await get_or_create_rg_settings(db, user_id, now=current_time)

    pending: dict[str, Any] = dict(rg.pending_limit_changes or {})
    immediate_notes: list[str] = []
    scheduled_notes: list[str] = []

    for attr_name, api_field, label in _LIMIT_FIELD_MAP:
        if attr_name not in payload.model_fields_set:
            continue

        current_val: Decimal | None = getattr(rg, attr_name)
        requested_val: Decimal | None = getattr(payload, attr_name)

        if current_val is None and requested_val is None:
            pending.pop(api_field, None)
            continue

        if current_val is None and requested_val is not None:
            # Setting a limit for the first time -> immediate
            setattr(rg, attr_name, _quantize(requested_val))
            pending.pop(api_field, None)
            immediate_notes.append(f"{label} set to ৳{requested_val:,.2f}")
        elif current_val is not None and requested_val is not None:
            cur_q = _quantize(current_val)
            req_q = _quantize(requested_val)
            if req_q < cur_q:
                # Lowering an existing limit -> immediate + cancel pending increase
                setattr(rg, attr_name, req_q)
                pending.pop(api_field, None)
                immediate_notes.append(f"{label} lowered to ৳{req_q:,.2f}")
            elif req_q == cur_q:
                # Keeping current limit -> cancels any pending increase
                pending.pop(api_field, None)
            else:
                # Increasing an existing limit -> 24-hour cooling-off queue
                effective_at = (current_time + LIMIT_INCREASE_COOLDOWN).isoformat()
                pending[api_field] = {
                    "requested_value_bdt": str(req_q),
                    "effective_at": effective_at,
                }
                scheduled_notes.append(f"{label} increase to ৳{req_q:,.2f} (24h delay)")
        else:
            # Removing an active limit (current is not None, requested is None) -> 24h queue
            effective_at = (current_time + LIMIT_INCREASE_COOLDOWN).isoformat()
            pending[api_field] = {
                "requested_value_bdt": None,
                "effective_at": effective_at,
            }
            scheduled_notes.append(f"{label} removal (24h delay)")

    if (
        "session_reminder_minutes" in payload.model_fields_set
        and payload.session_reminder_minutes is not None
    ):
        rg.session_reminder_minutes = payload.session_reminder_minutes
        immediate_notes.append(
            f"Session reminder set to {payload.session_reminder_minutes} min"
        )

    rg.pending_limit_changes = pending if pending else None
    rg.updated_at = current_time

    summary_parts: list[str] = []
    if immediate_notes:
        summary_parts.append("Applied immediately: " + "; ".join(immediate_notes) + ".")
    if scheduled_notes:
        summary_parts.append(
            "Scheduled after 24-hour cooling-off: " + "; ".join(scheduled_notes) + "."
        )

    if summary_parts:
        db.add(
            Notification(
                id=uuid.uuid4(),
                user_id=user_id,
                title="Responsible Gaming Limits Updated",
                message=" ".join(summary_parts),
                category=NotificationCategory.SAFETY,
                is_read=False,
                created_at=current_time,
            )
        )

    await db.commit()
    await db.refresh(rg)
    return serialize_rg_settings(rg, now=current_time)


async def _terminate_active_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
    target_status: GameSessionStatus,
    redis: RedisClient | None = None,
) -> None:
    active_sessions = (
        await db.execute(
            select(GameSession).where(
                GameSession.user_id == user_id,
                GameSession.status == GameSessionStatus.ACTIVE,
            )
        )
    ).scalars().all()

    cache = redis or redis_client
    tokens_to_evict: list[str] = []
    for sess in active_sessions:
        sess.status = target_status
        tokens_to_evict.append(RedisKeys.session(sess.session_token))

    if tokens_to_evict:
        try:
            await cache.delete(*tokens_to_evict)
        except Exception:
            pass


async def activate_cooling_off(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: CoolingOffRequest,
    now: datetime | None = None,
    redis: RedisClient | None = None,
) -> ResponsibleGamingSettingsResponse:
    """Activate or extend a cooling-off break; strictly forbids shortening an active break."""
    current_time = _utc_now(now)
    rg = await get_or_create_rg_settings(db, user_id, now=current_time)
    target_until = current_time + _COOLING_OFF_DELTAS[payload.duration]

    if rg.cooling_off_until is not None:
        existing_until = _ensure_utc(rg.cooling_off_until)
        if existing_until > current_time and target_until < existing_until:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An active cooling-off period cannot be shortened.",
            )

    rg.cooling_off_until = target_until
    rg.updated_at = current_time
    await _terminate_active_sessions(
        db, user_id, GameSessionStatus.EXPIRED, redis=redis
    )

    db.add(
        Notification(
            id=uuid.uuid4(),
            user_id=user_id,
            title="Cooling-Off Break Activated",
            message=(
                f"Deposits and gameplay are paused until {target_until.isoformat()}. "
                "Your withdrawable cash balance remains accessible."
            ),
            category=NotificationCategory.SAFETY,
            is_read=False,
            created_at=current_time,
        )
    )

    await db.commit()
    await db.refresh(rg)
    return serialize_rg_settings(rg, now=current_time)


async def activate_self_exclusion(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: SelfExclusionRequest,
    now: datetime | None = None,
    redis: RedisClient | None = None,
) -> ResponsibleGamingSettingsResponse:
    """Activate or extend self-exclusion; strictly forbids shortening or reversing early."""
    if payload.confirmed_consequences is not True:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Self-exclusion requires explicit confirmation of consequences.",
        )

    current_time = _utc_now(now)
    rg = await get_or_create_rg_settings(db, user_id, now=current_time)
    target_until = current_time + _SELF_EXCLUSION_DELTAS[payload.duration]

    if rg.self_excluded_until is not None:
        existing_until = _ensure_utc(rg.self_excluded_until)
        if existing_until > current_time and target_until < existing_until:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An active self-exclusion period cannot be shortened.",
            )

    rg.self_excluded_until = target_until
    rg.updated_at = current_time
    await _terminate_active_sessions(
        db, user_id, GameSessionStatus.CLOSED, redis=redis
    )

    db.add(
        Notification(
            id=uuid.uuid4(),
            user_id=user_id,
            title="Self-Exclusion Activated",
            message=(
                f"Game launches, deposits, and promo claims are disabled until "
                f"{target_until.isoformat()}. Contact Support if you need help withdrawing cash."
            ),
            category=NotificationCategory.SAFETY,
            is_read=False,
            created_at=current_time,
        )
    )

    await db.commit()
    await db.refresh(rg)
    return serialize_rg_settings(rg, now=current_time)


async def _sum_tx(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    tx_type: TransactionType,
    statuses: tuple[TransactionStatus, ...],
    since_utc: datetime,
) -> Decimal:
    total = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.user_id == user_id,
            Transaction.type == tx_type,
            Transaction.status.in_(statuses),
            Transaction.created_at >= since_utc,
        )
    )
    return _quantize(Decimal(str(total or ZERO_BDT)))


async def get_rg_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    now: datetime | None = None,
) -> ResponsibleGamingUsageResponse:
    """Compute today's deposits, today's wagers, rolling 7-day net loss, and remaining BDT allowances."""
    current_time = _utc_now(now)
    rg = await get_or_create_rg_settings(db, user_id, now=current_time)

    start_of_day = current_time.replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = current_time - timedelta(days=7)

    today_deposited = await _sum_tx(
        db,
        user_id=user_id,
        tx_type=TransactionType.DEPOSIT,
        statuses=(
            TransactionStatus.COMPLETED,
            TransactionStatus.PENDING,
            TransactionStatus.PROCESSING,
        ),
        since_utc=start_of_day,
    )
    today_wagered = await _sum_tx(
        db,
        user_id=user_id,
        tx_type=TransactionType.BET,
        statuses=(TransactionStatus.COMPLETED,),
        since_utc=start_of_day,
    )
    bets_7d = await _sum_tx(
        db,
        user_id=user_id,
        tx_type=TransactionType.BET,
        statuses=(TransactionStatus.COMPLETED,),
        since_utc=week_ago,
    )
    wins_7d = await _sum_tx(
        db,
        user_id=user_id,
        tx_type=TransactionType.WIN,
        statuses=(TransactionStatus.COMPLETED,),
        since_utc=week_ago,
    )
    rollbacks_7d = await _sum_tx(
        db,
        user_id=user_id,
        tx_type=TransactionType.ROLLBACK,
        statuses=(TransactionStatus.COMPLETED,),
        since_utc=week_ago,
    )
    weekly_net_loss = max(ZERO_BDT, _quantize(bets_7d - wins_7d - rollbacks_7d))

    rem_deposit = (
        max(ZERO_BDT, _quantize(rg.daily_deposit_limit_bdt - today_deposited))
        if rg.daily_deposit_limit_bdt is not None
        else None
    )
    rem_wager = (
        max(ZERO_BDT, _quantize(rg.daily_wager_limit_bdt - today_wagered))
        if rg.daily_wager_limit_bdt is not None
        else None
    )
    rem_loss = (
        max(ZERO_BDT, _quantize(rg.weekly_loss_limit_bdt - weekly_net_loss))
        if rg.weekly_loss_limit_bdt is not None
        else None
    )

    return ResponsibleGamingUsageResponse(
        todayDepositedBDT=float(today_deposited),
        todayWageredBDT=float(today_wagered),
        weeklyNetLossBDT=float(weekly_net_loss),
        remainingDailyDepositBDT=_to_optional_float(rem_deposit),
        remainingDailyWagerBDT=_to_optional_float(rem_wager),
        remainingWeeklyLossBDT=_to_optional_float(rem_loss),
    )
