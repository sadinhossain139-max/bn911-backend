from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import secrets
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.core.security import verify_password
from app.models import (
    Notification,
    NotificationCategory,
    PaymentChannel,
    PaymentMethod,
    Promotion,
    ResponsibleGamingSetting,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
    UserEWallet,
    UserPromotion,
    UserPromotionStatus,
    VipTierConfig,
    Wallet,
)
from app.schemas.wallet import (
    CreateEWalletRequest,
    DepositRequest,
    EWalletListResponse,
    PaginatedTransactionsResponse,
    TransactionResponse,
    UserEWalletResponse,
    WalletBalanceResponse,
    WalletMutationResponse,
    WithdrawRequest,
)
from app.services.rg_service import get_or_create_rg_settings

BD_TZ = timezone(timedelta(hours=6))
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")
BALANCE_CACHE_TTL_SECONDS = 60
DAILY_WITHDRAW_LIMIT_COUNT = 99
MAX_EWALLETS_PER_METHOD = 5


class InsufficientFundsError(HTTPException):
    """Structured error raised when available BDT balance is insufficient."""

    def __init__(self, detail: str = "Insufficient available BDT balance.") -> None:
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _quantize_bdt(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_future(dt: datetime | None) -> bool:
    if dt is None:
        return False
    return _ensure_utc(dt) > _utc_now()


def _generate_reference(prefix: str) -> str:
    token = secrets.token_hex(4).upper()
    return f"BN-{prefix}-{token}"


def _serialize_balance(wallet: Wallet) -> WalletBalanceResponse:
    synced_at = _ensure_utc(wallet.updated_at) if wallet.updated_at else _utc_now()
    return WalletBalanceResponse(
        availableBDT=float(_quantize_bdt(wallet.available_bdt)),
        bonusBDT=float(_quantize_bdt(wallet.bonus_bdt)),
        lockedBDT=float(_quantize_bdt(wallet.locked_bdt)),
        currency="BDT",
        lastSyncedAt=synced_at,
    )


def _serialize_transaction(tx: Transaction) -> TransactionResponse:
    created = _ensure_utc(tx.created_at) if tx.created_at else _utc_now()
    return TransactionResponse(
        id=str(tx.id),
        type=tx.type,
        method=tx.method,
        amountBDT=float(_quantize_bdt(tx.amount_bdt)),
        status=tx.status,
        reference=tx.reference,
        senderAccount=tx.sender_account,
        externalTrxId=tx.external_trx_id,
        createdAt=created,
        note=tx.note,
    )


async def _sync_balance_cache(redis: RedisClient, wallet: Wallet) -> WalletBalanceResponse:
    response = _serialize_balance(wallet)
    await redis.set_json(
        RedisKeys.balance(str(wallet.user_id)),
        response.model_dump(by_alias=True, mode="json"),
        ttl_seconds=BALANCE_CACHE_TTL_SECONDS,
    )
    return response


async def _lock_wallet(db: AsyncSession, user_id: uuid.UUID) -> Wallet:
    """Acquire a row-level lock on the player's BDT wallet inside the current transaction."""
    stmt = select(Wallet).where(Wallet.user_id == user_id).with_for_update()
    wallet = await db.scalar(stmt)
    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player wallet not found.",
        )
    if wallet.currency != "BDT":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unsupported wallet currency configuration.",
        )
    return wallet


async def _find_existing_idempotent_tx(
    db: AsyncSession,
    idempotency_key: str | None,
) -> Transaction | None:
    if not idempotency_key:
        return None
    cleaned = idempotency_key.strip()
    if not cleaned:
        return None
    return await db.scalar(
        select(Transaction).where(Transaction.idempotency_key == cleaned)
    )


async def _get_rg_settings(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> ResponsibleGamingSetting:
    return await get_or_create_rg_settings(db, user_id)


def _assert_not_restricted_for_play_or_deposit(
    rg: ResponsibleGamingSetting | None,
    *,
    action: str,
) -> None:
    if rg is None:
        return
    if _is_future(rg.self_excluded_until):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} is blocked while self-exclusion is active.",
        )
    if _is_future(rg.cooling_off_until):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{action} is paused during your active cooling-off period.",
        )


async def _sum_transactions(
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
    return _quantize_bdt(Decimal(str(total or ZERO_BDT)))


async def _maybe_upgrade_vip_tier(db: AsyncSession, user: User) -> None:
    tiers_result = await db.execute(
        select(VipTierConfig).order_by(VipTierConfig.min_wager_bdt.desc())
    )
    for tier in tiers_result.scalars().all():
        if user.total_wagered_bdt >= tier.min_wager_bdt:
            user.vip_tier = tier.name
            break


async def get_wallet_balance(
    db: AsyncSession,
    redis: RedisClient,
    user_id: uuid.UUID,
) -> WalletBalanceResponse:
    """Return cached BDT balance from Redis, falling back to PostgreSQL on cache miss."""
    cached = await redis.get_json(RedisKeys.balance(str(user_id)))
    if isinstance(cached, dict):
        return WalletBalanceResponse.model_validate(cached)

    wallet = await db.scalar(select(Wallet).where(Wallet.user_id == user_id))
    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player wallet not found.",
        )
    return await _sync_balance_cache(redis, wallet)


async def _attach_deposit_promo(
    db: AsyncSession,
    user_id: uuid.UUID,
    promotion_id: str | None,
    amount: Decimal,
) -> str:
    if not promotion_id:
        return ""
    promo: Promotion | None = None
    try:
        promo_uuid = uuid.UUID(promotion_id)
        promo = await db.scalar(
            select(Promotion).where(
                Promotion.id == promo_uuid,
                Promotion.is_active.is_(True),
            )
        )
    except ValueError:
        promo = await db.scalar(
            select(Promotion).where(
                Promotion.slug == promotion_id,
                Promotion.is_active.is_(True),
            )
        )
    if promo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected promotion was not found or is inactive.",
        )
    if amount < _quantize_bdt(promo.min_deposit_bdt):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"This promotion requires at least ৳{promo.min_deposit_bdt:,.2f} deposit.",
        )
    existing_opt = await db.scalar(
        select(UserPromotion.id).where(
            UserPromotion.user_id == user_id,
            UserPromotion.promotion_id == promo.id,
        )
    )
    if existing_opt is None:
        db.add(
            UserPromotion(
                id=uuid.uuid4(),
                user_id=user_id,
                promotion_id=promo.id,
                status=UserPromotionStatus.OPTED_IN,
                opted_in_at=_utc_now(),
            )
        )
    return f" | [Promo: {promo.title}]"


def _serialize_ewallet(ew: UserEWallet) -> UserEWalletResponse:
    return UserEWalletResponse(
        id=str(ew.id),
        method="bkash" if ew.method == "bkash" else "nagad",
        accountNumber=ew.account_number,
        accountName=ew.account_name,
        isDefault=bool(ew.is_default),
        createdAt=_ensure_utc(ew.created_at),
    )


async def _count_today_withdrawals(db: AsyncSession, user_id: uuid.UUID) -> int:
    today_bd = datetime.now(BD_TZ).date()
    start_bd_utc = datetime(
        today_bd.year, today_bd.month, today_bd.day, tzinfo=BD_TZ
    ).astimezone(timezone.utc)
    sql_floor = start_bd_utc - timedelta(days=1)
    rows = (
        await db.execute(
            select(Transaction.created_at).where(
                Transaction.user_id == user_id,
                Transaction.type == TransactionType.WITHDRAW,
                Transaction.status != TransactionStatus.FAILED,
                Transaction.created_at >= sql_floor,
            )
        )
    ).scalars().all()
    return sum(
        1 for ts in rows if _ensure_utc(ts).astimezone(BD_TZ).date() == today_bd
    )


async def list_user_ewallets(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> EWalletListResponse:
    rows = (
        await db.execute(
            select(UserEWallet)
            .where(UserEWallet.user_id == user_id)
            .order_by(UserEWallet.is_default.desc(), UserEWallet.created_at.desc())
        )
    ).scalars().all()
    used_today = await _count_today_withdrawals(db, user_id)
    remaining_today = max(0, DAILY_WITHDRAW_LIMIT_COUNT - used_today)
    return EWalletListResponse(
        maxPerMethod=MAX_EWALLETS_PER_METHOD,
        dailyWithdrawLimitCount=DAILY_WITHDRAW_LIMIT_COUNT,
        usedWithdrawCountToday=used_today,
        remainingWithdrawCountToday=remaining_today,
        minWithdrawBDT=100.0,
        maxWithdrawBDT=20000.0,
        items=[_serialize_ewallet(item) for item in rows],
    )


async def create_user_ewallet(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: CreateEWalletRequest,
) -> UserEWalletResponse:
    dup = await db.scalar(
        select(UserEWallet.id).where(
            UserEWallet.user_id == user_id,
            UserEWallet.method == payload.method,
            UserEWallet.account_number == payload.account_number,
        )
    )
    if dup is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="এই ই-ওয়ালেট নম্বরটি ইতিমধ্যে লিংক করা আছে।",
        )

    existing_method_count = int(
        await db.scalar(
            select(func.count(UserEWallet.id)).where(
                UserEWallet.user_id == user_id,
                UserEWallet.method == payload.method,
            )
        )
        or 0
    )
    if existing_method_count >= MAX_EWALLETS_PER_METHOD:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"প্রতিটি মেথডে সর্বোচ্চ {MAX_EWALLETS_PER_METHOD}টি ওয়ালেট লিংক করা যাবে।",
        )

    ew = UserEWallet(
        id=uuid.uuid4(),
        user_id=user_id,
        method=payload.method,
        account_number=payload.account_number,
        account_name=payload.account_name,
        is_default=(existing_method_count == 0),
        created_at=_utc_now(),
    )
    db.add(ew)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="এই ই-ওয়ালেট নম্বরটি ইতিমধ্যে লিংক করা আছে।",
        ) from exc
    await db.refresh(ew)
    return _serialize_ewallet(ew)


async def delete_user_ewallet(
    db: AsyncSession,
    user_id: uuid.UUID,
    ewallet_id: uuid.UUID,
) -> dict[str, bool]:
    ew = await db.scalar(
        select(UserEWallet).where(
            UserEWallet.id == ewallet_id,
            UserEWallet.user_id == user_id,
        )
    )
    if ew is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Linked e-wallet not found.",
        )
    was_default = ew.is_default
    method = ew.method
    await db.delete(ew)
    await db.commit()

    if was_default:
        next_ew = await db.scalar(
            select(UserEWallet)
            .where(UserEWallet.user_id == user_id, UserEWallet.method == method)
            .order_by(UserEWallet.created_at.asc())
        )
        if next_ew is not None:
            next_ew.is_default = True
            await db.commit()

    return {"deleted": True}


async def get_paginated_transactions(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    tx_type: TransactionType | None = None,
    tx_status: TransactionStatus | None = None,
    date_range: Literal["today", "yesterday", "7d", "30d", "all"] | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    page: int = 1,
    page_size: int = 10,
) -> PaginatedTransactionsResponse:
    """Return indexed, paginated BDT transactions ordered by created_at DESC with optional BD date window."""
    safe_page = max(1, page)
    safe_page_size = max(1, min(100, page_size))

    conditions = [Transaction.user_id == user_id]
    if tx_type is not None:
        conditions.append(Transaction.type == tx_type)
    if tx_status is not None:
        conditions.append(Transaction.status == tx_status)

    bd_start: date | None = None
    bd_end: date | None = None
    today_bd = datetime.now(BD_TZ).date()

    if start_date is not None or end_date is not None:
        bd_start = start_date or end_date
        bd_end = end_date or start_date
        if bd_start is not None and bd_end is not None and bd_end < bd_start:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="endDate must be on or after startDate.",
            )
    elif date_range and date_range != "all":
        if date_range == "today":
            bd_start, bd_end = today_bd, today_bd
        elif date_range == "yesterday":
            yday = today_bd - timedelta(days=1)
            bd_start, bd_end = yday, yday
        elif date_range == "7d":
            bd_start, bd_end = today_bd - timedelta(days=6), today_bd
        elif date_range == "30d":
            bd_start, bd_end = today_bd - timedelta(days=29), today_bd

    if bd_start is not None and bd_end is not None:
        start_utc = datetime(
            bd_start.year, bd_start.month, bd_start.day, tzinfo=BD_TZ
        ).astimezone(timezone.utc)
        end_utc = datetime(
            bd_end.year, bd_end.month, bd_end.day, tzinfo=BD_TZ
        ).astimezone(timezone.utc) + timedelta(days=1)

        all_candidates = (
            await db.execute(
                select(Transaction)
                .where(
                    *conditions,
                    Transaction.created_at >= start_utc - timedelta(days=1),
                    Transaction.created_at <= end_utc + timedelta(days=1),
                )
                .order_by(Transaction.created_at.desc(), Transaction.id.desc())
            )
        ).scalars().all()

        filtered_rows = [
            tx
            for tx in all_candidates
            if bd_start <= _ensure_utc(tx.created_at).astimezone(BD_TZ).date() <= bd_end
        ]
        total = len(filtered_rows)
        total_pages = max(1, math.ceil(total / safe_page_size))
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_page_size
        rows = filtered_rows[offset : offset + safe_page_size]
    else:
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

    return PaginatedTransactionsResponse(
        items=[_serialize_transaction(tx) for tx in rows],
        total=total,
        page=clamped_page,
        pageSize=safe_page_size,
        totalPages=total_pages,
    )


async def create_deposit(
    db: AsyncSession,
    redis: RedisClient,
    user_id: uuid.UUID,
    payload: DepositRequest,
    idempotency_key: str | None = None,
) -> WalletMutationResponse:
    """
    Create a BDT deposit enforcing RG cooling-off, self-exclusion, and daily deposit limits.
    When channelId or trxId is provided (or outside development), records a pending manual
    bKash/Nagad deposit awaiting Admin verification (never self-credits available_bdt).
    """
    amount = _quantize_bdt(payload.amount_bdt)
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None

    existing = await _find_existing_idempotent_tx(db, clean_key)
    if existing is not None:
        balance = await get_wallet_balance(db, redis, user_id)
        return WalletMutationResponse(
            transaction=_serialize_transaction(existing),
            balance=balance,
        )

    rg = await _get_rg_settings(db, user_id)
    _assert_not_restricted_for_play_or_deposit(rg, action="Depositing")

    if rg is not None and rg.daily_deposit_limit_bdt is not None:
        start_of_day = _utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_deposited = await _sum_transactions(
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
        daily_limit = _quantize_bdt(rg.daily_deposit_limit_bdt)
        if today_deposited + amount > daily_limit:
            remaining = max(ZERO_BDT, daily_limit - today_deposited)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Deposit exceeds your daily deposit limit of ৳{daily_limit:,.2f}. "
                    f"Remaining daily allowance: ৳{remaining:,.2f}."
                ),
            )

    effective_sender = payload.sender_account or payload.account_ref or ""
    promo_suffix = await _attach_deposit_promo(db, user_id, payload.promotion_id, amount)
    is_manual_flow = (
        (payload.channel_id is not None)
        or (payload.trx_id is not None)
        or (get_settings().app_env != "development")
    )

    if is_manual_flow:
        if not payload.trx_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Transaction ID (TrxID) is required for bKash/Nagad deposits.",
            )

        effective_method: PaymentMethod
        note: str
        if payload.channel_id is not None:
            channel = await db.scalar(
                select(PaymentChannel).where(PaymentChannel.id == payload.channel_id)
            )
            if channel is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Payment channel not found.",
                )
            if not channel.is_active:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected payment channel is currently inactive.",
                )
            if payload.method is not None and payload.method.value != channel.method:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected payment method does not match the payment channel.",
                )
            min_ch = _quantize_bdt(channel.min_deposit_bdt)
            max_ch = _quantize_bdt(channel.max_deposit_bdt)
            if amount < min_ch or amount > max_ch:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Deposit amount for {channel.label} must be between "
                        f"৳{min_ch:,.2f} and ৳{max_ch:,.2f}."
                    ),
                )
            effective_method = PaymentMethod(channel.method)
            note = f"{channel.label} ({channel.account_number}) | TrxID: {payload.trx_id}{promo_suffix}"
        else:
            if payload.method is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Payment method is required.",
                )
            effective_method = payload.method
            note = (
                f"{effective_method.value.upper()} deposit ({effective_sender}) "
                f"| TrxID: {payload.trx_id}{promo_suffix}"
            )

        dup_trx = await db.scalar(
            select(Transaction.id).where(
                Transaction.type == TransactionType.DEPOSIT,
                Transaction.status != TransactionStatus.FAILED,
                func.lower(Transaction.external_trx_id) == payload.trx_id.lower(),
            )
        )
        if dup_trx is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Transaction ID (TrxID) has already been submitted.",
            )

        wallet = await _lock_wallet(db, user_id)
        now = _utc_now()
        current_bal = _quantize_bdt(wallet.available_bdt)

        tx = Transaction(
            id=uuid.uuid4(),
            user_id=user_id,
            type=TransactionType.DEPOSIT,
            method=effective_method,
            amount_bdt=amount,
            balance_before_bdt=current_bal,
            balance_after_bdt=current_bal,
            status=TransactionStatus.PENDING,
            reference=_generate_reference("DEP"),
            idempotency_key=clean_key,
            sender_account=effective_sender,
            external_trx_id=payload.trx_id,
            note=note,
            created_at=now,
        )
        db.add(tx)
        await db.commit()
        await db.refresh(wallet)
        await db.refresh(tx)

        balance_resp = await _sync_balance_cache(redis, wallet)
        return WalletMutationResponse(
            transaction=_serialize_transaction(tx),
            balance=balance_resp,
        )

    # Development-only instant sandbox deposit when channelId and trxId are omitted
    if payload.method is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment method is required.",
        )

    wallet = await _lock_wallet(db, user_id)
    now = _utc_now()
    before = _quantize_bdt(wallet.available_bdt)
    after = _quantize_bdt(before + amount)

    wallet.available_bdt = after
    wallet.updated_at = now

    tx = Transaction(
        id=uuid.uuid4(),
        user_id=user_id,
        type=TransactionType.DEPOSIT,
        method=payload.method,
        amount_bdt=amount,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.COMPLETED,
        reference=_generate_reference("DEP"),
        idempotency_key=clean_key,
        sender_account=effective_sender,
        note=f"{payload.method.value.upper()} deposit ({effective_sender}){promo_suffix}",
        created_at=now,
    )
    db.add(tx)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


async def create_withdraw(
    db: AsyncSession,
    redis: RedisClient,
    user_id: uuid.UUID,
    payload: WithdrawRequest,
    idempotency_key: str | None = None,
) -> WalletMutationResponse:
    """
    Request a BDT withdrawal strictly from available_bdt (never bonus_bdt).
    Permitted even during cooling-off/self-exclusion per Responsible Gaming policy.
    """
    amount = _quantize_bdt(payload.amount_bdt)
    clean_key = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None

    existing = await _find_existing_idempotent_tx(db, clean_key)
    if existing is not None:
        balance = await get_wallet_balance(db, redis, user_id)
        return WalletMutationResponse(
            transaction=_serialize_transaction(existing),
            balance=balance,
        )

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player not found.",
        )
    if not user.withdraw_password_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WITHDRAW_PASSWORD_NOT_SET: Please set your withdrawal password first.",
        )
    provided_pw = payload.withdraw_password.strip() if payload.withdraw_password else ""
    if not provided_pw or not verify_password(provided_pw, user.withdraw_password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect withdrawal password.",
        )

    used_today = await _count_today_withdrawals(db, user_id)
    if used_today >= DAILY_WITHDRAW_LIMIT_COUNT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Daily withdrawal limit ({DAILY_WITHDRAW_LIMIT_COUNT} times) reached.",
        )

    resolved_account = payload.account_ref or ""
    note = f"{payload.method.value.upper()} withdrawal to {resolved_account}"
    if payload.ewallet_id is not None:
        ew = await db.scalar(
            select(UserEWallet).where(
                UserEWallet.id == payload.ewallet_id,
                UserEWallet.user_id == user_id,
            )
        )
        if ew is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Linked e-wallet not found.",
            )
        if ew.method != payload.method.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected e-wallet method does not match withdrawal method.",
            )
        resolved_account = ew.account_number
        note = f"{payload.method.value.upper()} withdrawal to {ew.account_name} ({resolved_account})"

    wallet = await _lock_wallet(db, user_id)
    before = _quantize_bdt(wallet.available_bdt)
    if before < amount:
        raise InsufficientFundsError("Insufficient available BDT balance.")

    now = _utc_now()
    after = _quantize_bdt(before - amount)
    wallet.available_bdt = after
    wallet.updated_at = now

    tx = Transaction(
        id=uuid.uuid4(),
        user_id=user_id,
        type=TransactionType.WITHDRAW,
        method=payload.method,
        amount_bdt=amount,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.PENDING,
        reference=_generate_reference("WDR"),
        idempotency_key=clean_key,
        sender_account=resolved_account,
        note=note,
        created_at=now,
    )
    db.add(tx)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


# ---------------------------------------------------------------------------
# Admin Deposit / Withdrawal Review Decisions
# ---------------------------------------------------------------------------


async def admin_approve_transaction(
    db: AsyncSession,
    redis: RedisClient,
    tx_id: uuid.UUID,
    admin_note: str | None = None,
) -> WalletMutationResponse:
    """Atomically approve a pending deposit (credit wallet) or pending withdrawal (finalize)."""
    tx = await db.scalar(
        select(Transaction).where(Transaction.id == tx_id).with_for_update()
    )
    if tx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found.",
        )
    if tx.type not in (TransactionType.DEPOSIT, TransactionType.WITHDRAW):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only deposit and withdrawal transactions can be approved.",
        )
    if tx.status != TransactionStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Transaction is already {tx.status.value}.",
        )

    wallet = await _lock_wallet(db, tx.user_id)
    now = _utc_now()
    amount = _quantize_bdt(tx.amount_bdt)
    clean_note = admin_note.strip() if admin_note and admin_note.strip() else None

    if tx.type == TransactionType.DEPOSIT:
        before = _quantize_bdt(wallet.available_bdt)
        after = _quantize_bdt(before + amount)
        wallet.available_bdt = after
        wallet.updated_at = now
        tx.balance_before_bdt = before
        tx.balance_after_bdt = after
        tx.status = TransactionStatus.COMPLETED
        if clean_note:
            tx.note = f"{tx.note} | Admin: {clean_note}" if tx.note else f"Admin: {clean_note}"

        notif = Notification(
            id=uuid.uuid4(),
            user_id=tx.user_id,
            title="Deposit Approved",
            message=(
                f"Your ৳{amount:,.2f} deposit ({tx.reference}) has been approved "
                "and added to your available balance."
            ),
            category=NotificationCategory.WALLET,
            is_read=False,
            created_at=now,
        )
    else:
        tx.status = TransactionStatus.COMPLETED
        if clean_note:
            tx.note = f"{tx.note} | Admin: {clean_note}" if tx.note else f"Admin: {clean_note}"

        notif = Notification(
            id=uuid.uuid4(),
            user_id=tx.user_id,
            title="Withdrawal Completed",
            message=f"Your ৳{amount:,.2f} withdrawal ({tx.reference}) has been processed.",
            category=NotificationCategory.WALLET,
            is_read=False,
            created_at=now,
        )

    db.add(notif)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


async def admin_reject_transaction(
    db: AsyncSession,
    redis: RedisClient,
    tx_id: uuid.UUID,
    reason: str,
) -> WalletMutationResponse:
    """Reject a pending deposit or reject & atomically refund a pending withdrawal."""
    clean_reason = reason.strip()
    if not clean_reason:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rejection reason is required.",
        )

    tx = await db.scalar(
        select(Transaction).where(Transaction.id == tx_id).with_for_update()
    )
    if tx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found.",
        )
    if tx.type not in (TransactionType.DEPOSIT, TransactionType.WITHDRAW):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only deposit and withdrawal transactions can be rejected.",
        )
    if tx.status != TransactionStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Transaction is already {tx.status.value}.",
        )

    wallet = await _lock_wallet(db, tx.user_id)
    now = _utc_now()
    amount = _quantize_bdt(tx.amount_bdt)

    tx.status = TransactionStatus.FAILED
    tx.note = f"{tx.note} | Rejected: {clean_reason}" if tx.note else f"Rejected: {clean_reason}"

    if tx.type == TransactionType.DEPOSIT:
        notif = Notification(
            id=uuid.uuid4(),
            user_id=tx.user_id,
            title="Deposit Rejected",
            message=(
                f"Your ৳{amount:,.2f} deposit ({tx.reference}) was rejected: {clean_reason}"
            ),
            category=NotificationCategory.WALLET,
            is_read=False,
            created_at=now,
        )
    else:
        before = _quantize_bdt(wallet.available_bdt)
        after = _quantize_bdt(before + amount)
        wallet.available_bdt = after
        wallet.updated_at = now

        notif = Notification(
            id=uuid.uuid4(),
            user_id=tx.user_id,
            title="Withdrawal Rejected & Refunded",
            message=(
                f"Your ৳{amount:,.2f} withdrawal ({tx.reference}) was rejected "
                f"({clean_reason}) and refunded to your wallet."
            ),
            category=NotificationCategory.WALLET,
            is_read=False,
            created_at=now,
        )

    db.add(notif)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


# ---------------------------------------------------------------------------
# Seamless Provider Ledger Primitives (SoftAggregator callbacks)
# ---------------------------------------------------------------------------


async def apply_game_debit(
    db: AsyncSession,
    redis: RedisClient,
    *,
    user_id: uuid.UUID,
    amount_bdt: Decimal,
    idempotency_key: str,
    provider_round_id: str,
    game_slug: str,
    note: str | None = None,
) -> WalletMutationResponse:
    """Atomically debit available_bdt for a seamless game wager with RG & idempotency guards."""
    clean_key = idempotency_key.strip()
    if not clean_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="idempotency_key is required for game debits.",
        )

    amount = _quantize_bdt(amount_bdt)
    if amount <= ZERO_BDT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Debit amount must be greater than 0.00 BDT.",
        )

    existing = await _find_existing_idempotent_tx(db, clean_key)
    if existing is not None:
        balance = await get_wallet_balance(db, redis, user_id)
        return WalletMutationResponse(
            transaction=_serialize_transaction(existing),
            balance=balance,
        )

    rg = await _get_rg_settings(db, user_id)
    _assert_not_restricted_for_play_or_deposit(rg, action="Wagering")

    if rg is not None and rg.daily_wager_limit_bdt is not None:
        start_of_day = _utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_wagered = await _sum_transactions(
            db,
            user_id=user_id,
            tx_type=TransactionType.BET,
            statuses=(TransactionStatus.COMPLETED,),
            since_utc=start_of_day,
        )
        limit = _quantize_bdt(rg.daily_wager_limit_bdt)
        if today_wagered + amount > limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Wager exceeds your daily wager limit of ৳{limit:,.2f}.",
            )

    if rg is not None and rg.weekly_loss_limit_bdt is not None:
        week_ago = _utc_now() - timedelta(days=7)
        bets_7d = await _sum_transactions(
            db,
            user_id=user_id,
            tx_type=TransactionType.BET,
            statuses=(TransactionStatus.COMPLETED,),
            since_utc=week_ago,
        )
        wins_7d = await _sum_transactions(
            db,
            user_id=user_id,
            tx_type=TransactionType.WIN,
            statuses=(TransactionStatus.COMPLETED,),
            since_utc=week_ago,
        )
        rollbacks_7d = await _sum_transactions(
            db,
            user_id=user_id,
            tx_type=TransactionType.ROLLBACK,
            statuses=(TransactionStatus.COMPLETED,),
            since_utc=week_ago,
        )
        net_loss_7d = max(ZERO_BDT, bets_7d - wins_7d - rollbacks_7d)
        loss_limit = _quantize_bdt(rg.weekly_loss_limit_bdt)
        if net_loss_7d + amount > loss_limit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Wager exceeds your weekly loss limit of ৳{loss_limit:,.2f}.",
            )

    wallet = await _lock_wallet(db, user_id)
    before = _quantize_bdt(wallet.available_bdt)
    if before < amount:
        raise InsufficientFundsError("Insufficient available BDT balance.")

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player not found.",
        )

    now = _utc_now()
    after = _quantize_bdt(before - amount)
    wallet.available_bdt = after
    wallet.updated_at = now

    user.total_wagered_bdt = _quantize_bdt(user.total_wagered_bdt + amount)
    await _maybe_upgrade_vip_tier(db, user)

    tx = Transaction(
        id=uuid.uuid4(),
        user_id=user_id,
        type=TransactionType.BET,
        method=None,
        amount_bdt=amount,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.COMPLETED,
        reference=_generate_reference("BET"),
        idempotency_key=clean_key,
        provider_round_id=provider_round_id,
        game_slug=game_slug,
        note=note or f"Game wager ({game_slug})",
        created_at=now,
    )
    db.add(tx)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)

    # Contribute 1% of settled wager to Redis progressive BDT jackpot pool
    try:
        from app.services.catalog_service import increment_jackpot_pool

        contribution = max(TWO_PLACES, _quantize_bdt(amount * Decimal("0.01")))
        await increment_jackpot_pool(redis, contribution)
    except Exception:
        pass

    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


async def apply_game_credit(
    db: AsyncSession,
    redis: RedisClient,
    *,
    user_id: uuid.UUID,
    amount_bdt: Decimal,
    idempotency_key: str,
    provider_round_id: str,
    game_slug: str,
    note: str | None = None,
) -> WalletMutationResponse:
    """Atomically credit available_bdt for a game win/settlement (>= 0.00 BDT) idempotently."""
    clean_key = idempotency_key.strip()
    if not clean_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="idempotency_key is required for game credits.",
        )

    amount = _quantize_bdt(amount_bdt)
    if amount < ZERO_BDT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Credit amount cannot be negative.",
        )

    existing = await _find_existing_idempotent_tx(db, clean_key)
    if existing is not None:
        balance = await get_wallet_balance(db, redis, user_id)
        return WalletMutationResponse(
            transaction=_serialize_transaction(existing),
            balance=balance,
        )

    wallet = await _lock_wallet(db, user_id)
    now = _utc_now()
    before = _quantize_bdt(wallet.available_bdt)
    after = _quantize_bdt(before + amount)

    wallet.available_bdt = after
    wallet.updated_at = now

    tx = Transaction(
        id=uuid.uuid4(),
        user_id=user_id,
        type=TransactionType.WIN,
        method=None,
        amount_bdt=amount,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.COMPLETED,
        reference=_generate_reference("WIN"),
        idempotency_key=clean_key,
        provider_round_id=provider_round_id,
        game_slug=game_slug,
        note=note or f"Game payout ({game_slug})",
        created_at=now,
    )
    db.add(tx)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return WalletMutationResponse(
        transaction=_serialize_transaction(tx),
        balance=balance_resp,
    )


async def apply_game_rollback(
    db: AsyncSession,
    redis: RedisClient,
    *,
    user_id: uuid.UUID,
    original_idempotency_key: str,
    rollback_idempotency_key: str,
    provider_round_id: str | None = None,
    game_slug: str | None = None,
) -> tuple[TransactionResponse | None, WalletBalanceResponse]:
    """
    Idempotently refund an existing 'bet' transaction.
    If the original bet does not exist, safely returns (None, current_balance) with no phantom credit.
    """
    clean_rbk_key = rollback_idempotency_key.strip()
    if not clean_rbk_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="rollback_idempotency_key is required.",
        )

    existing_rbk = await _find_existing_idempotent_tx(db, clean_rbk_key)
    if existing_rbk is not None:
        balance = await get_wallet_balance(db, redis, user_id)
        return _serialize_transaction(existing_rbk), balance

    original_tx = await db.scalar(
        select(Transaction).where(
            Transaction.idempotency_key == original_idempotency_key.strip(),
            Transaction.user_id == user_id,
            Transaction.type == TransactionType.BET,
        )
    )
    if original_tx is None:
        balance = await get_wallet_balance(db, redis, user_id)
        return None, balance

    wallet = await _lock_wallet(db, user_id)
    now = _utc_now()
    refund_amount = _quantize_bdt(original_tx.amount_bdt)
    before = _quantize_bdt(wallet.available_bdt)
    after = _quantize_bdt(before + refund_amount)

    wallet.available_bdt = after
    wallet.updated_at = now

    user = await db.scalar(select(User).where(User.id == user_id))
    if user is not None:
        user.total_wagered_bdt = max(
            ZERO_BDT, _quantize_bdt(user.total_wagered_bdt - refund_amount)
        )

    rbk_tx = Transaction(
        id=uuid.uuid4(),
        user_id=user_id,
        type=TransactionType.ROLLBACK,
        method=None,
        amount_bdt=refund_amount,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.COMPLETED,
        reference=_generate_reference("RBK"),
        idempotency_key=clean_rbk_key,
        provider_round_id=provider_round_id or original_tx.provider_round_id,
        game_slug=game_slug or original_tx.game_slug,
        note=f"Rollback for {original_tx.reference}",
        created_at=now,
    )
    db.add(rbk_tx)
    await db.commit()
    await db.refresh(wallet)
    await db.refresh(rbk_tx)

    balance_resp = await _sync_balance_cache(redis, wallet)
    return _serialize_transaction(rbk_tx), balance_resp
