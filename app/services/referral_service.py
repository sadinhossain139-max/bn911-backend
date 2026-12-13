from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Transaction, TransactionStatus, TransactionType, User
from app.schemas.referral import ReferralSummaryResponse, ReferredUserItem
from app.services.auth_service import generate_unique_referral_code
from app.services.catalog_service import mask_username

TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def get_referral_summary(
    db: AsyncSession,
    user: User,
) -> ReferralSummaryResponse:
    """Return player's referral code, invite link, active counts, and masked referred list."""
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
    depositor_ids: set[object] = set()
    if referred_ids:
        dep_rows = (
            await db.execute(
                select(Transaction.user_id)
                .where(
                    Transaction.user_id.in_(referred_ids),
                    Transaction.type == TransactionType.DEPOSIT,
                    Transaction.status == TransactionStatus.COMPLETED,
                )
                .distinct()
            )
        ).scalars().all()
        depositor_ids = set(dep_rows)

    active_count = sum(
        1
        for u in referred_users
        if u.is_active and (u.total_wagered_bdt > ZERO_BDT or u.id in depositor_ids)
    )

    bonus_total = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.user_id == user.id,
            Transaction.type == TransactionType.BONUS,
            Transaction.status == TransactionStatus.COMPLETED,
            func.lower(func.coalesce(Transaction.note, "")).like("%referral%"),
        )
    )
    quantized_bonus = Decimal(str(bonus_total or ZERO_BDT)).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )

    base_url = get_settings().frontend_base_url.rstrip("/")
    referral_link = f"{base_url}/auth/register?ref={user.referral_code}"

    items = [
        ReferredUserItem(
            id=str(ref_user.id),
            usernameMasked=mask_username(ref_user.username),
            joinedAt=_ensure_utc(ref_user.created_at),
            isActive=bool(
                ref_user.is_active
                and (ref_user.total_wagered_bdt > ZERO_BDT or ref_user.id in depositor_ids)
            ),
        )
        for ref_user in referred_users
    ]

    return ReferralSummaryResponse(
        referralCode=user.referral_code,
        referralLink=referral_link,
        totalReferredCount=len(referred_users),
        activeReferredCount=active_count,
        totalBonusEarnedBDT=float(quantized_bonus),
        referrals=items,
    )
