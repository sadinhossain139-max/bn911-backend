from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password, verify_password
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
    SetWithdrawPasswordRequest,
    SetWithdrawPasswordResponse,
    UpdateProfileRequest,
)
from app.services.auth_service import build_user_profile

TWO_PLACES = Decimal("0.01")
GAMING_TX_TYPES: tuple[TransactionType, ...] = (
    TransactionType.BET,
    TransactionType.WIN,
    TransactionType.ROLLBACK,
)


def _quantize_bdt(value: object) -> Decimal:
    return Decimal(str(value if value is not None else "0.00")).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


async def update_my_profile(
    db: AsyncSession,
    user: User,
    payload: UpdateProfileRequest,
) -> UserProfileResponse:
    """Update authenticated player's displayName and/or unique email."""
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

    if payload.display_name is not None:
        user.display_name = payload.display_name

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
