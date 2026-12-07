from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import secrets
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import RedisClient
from app.models import (
    KycStatus,
    Notification,
    NotificationCategory,
    Promotion,
    SupportTicket,
    SupportTicketStatus,
    User,
    UserPromotion,
    UserPromotionStatus,
    VipTierConfig,
)
from app.schemas.engagement import (
    CreateSupportTicketRequest,
    KycStatusResponse,
    KycSubmitRequest,
    NotificationResponse,
    PromotionResponse,
    SupportTicketResponse,
    UserPromotionResponse,
    VipStatusResponse,
    VipTierResponse,
)
from app.services.rg_service import assert_player_not_restricted

VIP_TIERS_CACHE_KEY = "bn911:vip:tiers"
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")

_TOPIC_DEFAULT_SUBJECTS: dict[str, str] = {
    "wallet": "Wallet & BDT Payment Inquiry",
    "kyc": "Identity Verification (KYC) Inquiry",
    "technical": "Technical Support Request",
    "responsible_gaming": "Responsible Gaming Assistance",
    "other": "General Support Inquiry",
}

_KYC_MESSAGES: dict[KycStatus, str] = {
    KycStatus.UNVERIFIED: "Identity verification has not been submitted yet.",
    KycStatus.PENDING: "Your identity documents are under review (typically 24-48 hours).",
    KycStatus.VERIFIED: "Your identity is verified. Full BDT withdrawal limits are active.",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _mask_document_number(doc_number: str) -> str:
    clean = doc_number.strip()
    if len(clean) <= 4:
        return "****"
    return f"****{clean[-4:]}"


def _map_user_promo_status(st: UserPromotionStatus) -> str:
    if st == UserPromotionStatus.OPTED_IN:
        return "active"
    if st == UserPromotionStatus.COMPLETED:
        return "completed"
    return "expired"


def _serialize_promotion(promo: Promotion) -> PromotionResponse:
    return PromotionResponse(
        id=str(promo.id),
        slug=promo.slug,
        title=promo.title,
        category=promo.category,
        badge=promo.badge,
        headlineAmount=promo.headline_amount,
        summary=promo.summary,
        wageringRequirement=promo.wagering_requirement,
        minDepositBDT=float(promo.min_deposit_bdt),
        expiresAt=_ensure_utc(promo.expires_at).isoformat(),
        terms=list(promo.terms or []),
    )


def _serialize_notification(notif: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=str(notif.id),
        title=notif.title,
        message=notif.message,
        createdAt=_ensure_utc(notif.created_at).isoformat(),
        read=notif.is_read,
        category=notif.category,
    )


def _serialize_ticket(
    ticket: SupportTicket,
    *,
    subject_override: str | None = None,
) -> SupportTicketResponse:
    subject = subject_override or _TOPIC_DEFAULT_SUBJECTS.get(
        ticket.topic,
        ticket.topic.replace("_", " ").title(),
    )
    return SupportTicketResponse(
        id=str(ticket.id),
        reference=ticket.ticket_code,
        topic=ticket.topic,
        subject=subject,
        message=ticket.message,
        status=ticket.status.value if hasattr(ticket.status, "value") else str(ticket.status),
        createdAt=_ensure_utc(ticket.created_at).isoformat(),
    )


# ---------------------------------------------------------------------------
# Promotions
# ---------------------------------------------------------------------------


async def list_promotions(db: AsyncSession) -> list[PromotionResponse]:
    now = _utc_now()
    rows = (
        await db.execute(
            select(Promotion)
            .where(Promotion.is_active.is_(True), Promotion.expires_at > now)
            .order_by(Promotion.created_at.asc(), Promotion.title.asc())
        )
    ).scalars().all()
    return [_serialize_promotion(p) for p in rows]


async def list_user_promotions(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> list[UserPromotionResponse]:
    rows = (
        await db.execute(
            select(UserPromotion, Promotion)
            .join(Promotion, Promotion.id == UserPromotion.promotion_id)
            .where(UserPromotion.user_id == user_id)
            .order_by(UserPromotion.opted_in_at.desc())
        )
    ).all()

    return [
        UserPromotionResponse(
            id=str(up.id),
            promotionSlug=promo.slug,
            promotionTitle=promo.title,
            status=_map_user_promo_status(up.status),  # type: ignore[arg-type]
            wageringProgressBDT=float(up.wagered_bdt),
            claimedAt=_ensure_utc(up.opted_in_at).isoformat(),
        )
        for up, promo in rows
    ]


async def claim_promotion(
    db: AsyncSession,
    user_id: uuid.UUID,
    promo_slug: str,
) -> UserPromotionResponse:
    await assert_player_not_restricted(db, user_id, action="Claiming promotions")

    now = _utc_now()
    promo = await db.scalar(
        select(Promotion).where(
            Promotion.slug == promo_slug,
            Promotion.is_active.is_(True),
            Promotion.expires_at > now,
        )
    )
    if promo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Promotion "{promo_slug}" is unavailable or has expired.',
        )

    existing = await db.scalar(
        select(UserPromotion).where(
            UserPromotion.user_id == user_id,
            UserPromotion.promotion_id == promo.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You have already opted in to this promotion.",
        )

    user_promo = UserPromotion(
        id=uuid.uuid4(),
        user_id=user_id,
        promotion_id=promo.id,
        status=UserPromotionStatus.OPTED_IN,
        bonus_awarded_bdt=ZERO_BDT,
        wagered_bdt=ZERO_BDT,
        wagering_target_bdt=ZERO_BDT,
        opted_in_at=now,
    )
    notif = Notification(
        id=uuid.uuid4(),
        user_id=user_id,
        title=f"Opted in: {promo.title}",
        message=(
            f"You opted in to {promo.title} ({promo.headline_amount}, "
            f"{promo.wagering_requirement} wagering)."
        ),
        category=NotificationCategory.PROMO,
        is_read=False,
        created_at=now,
    )
    db.add_all([user_promo, notif])
    await db.commit()
    await db.refresh(user_promo)

    return UserPromotionResponse(
        id=str(user_promo.id),
        promotionSlug=promo.slug,
        promotionTitle=promo.title,
        status="active",
        wageringProgressBDT=float(user_promo.wagered_bdt),
        claimedAt=_ensure_utc(user_promo.opted_in_at).isoformat(),
    )


# ---------------------------------------------------------------------------
# VIP
# ---------------------------------------------------------------------------


async def list_vip_tiers(
    db: AsyncSession,
    redis: RedisClient,
) -> list[VipTierResponse]:
    cached = await redis.get_json(VIP_TIERS_CACHE_KEY)
    if isinstance(cached, list) and cached:
        return [VipTierResponse.model_validate(item) for item in cached]

    rows = (
        await db.execute(
            select(VipTierConfig).order_by(VipTierConfig.min_wager_bdt.asc())
        )
    ).scalars().all()

    tiers = [
        VipTierResponse(
            name=row.name,
            minWagerBDT=float(row.min_wager_bdt),
            cashbackPercent=float(row.cashback_percent),
            weeklyBonusBDT=float(row.weekly_bonus_bdt),
            dailyWithdrawLimitBDT=float(row.daily_withdraw_limit_bdt),
            dedicatedHost=row.dedicated_host,
            birthdayGiftBDT=float(row.birthday_gift_bdt),
            perks=list(row.perks or []),
        )
        for row in rows
    ]

    if tiers:
        await redis.set_json(
            VIP_TIERS_CACHE_KEY,
            [t.model_dump(by_alias=True) for t in tiers],
            ttl_seconds=600,
        )
    return tiers


async def get_user_vip_status(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
) -> VipStatusResponse:
    tiers = await list_vip_tiers(db, redis)
    total_wagered = user.total_wagered_bdt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    current_idx = next(
        (idx for idx, tier in enumerate(tiers) if tier.name == user.vip_tier),
        0,
    )

    if not tiers or current_idx >= len(tiers) - 1:
        next_tier = None
        remaining = ZERO_BDT
        progress_pct = 100 if tiers else 0
    else:
        current_min = Decimal(str(tiers[current_idx].min_wager_bdt))
        next_tier_obj = tiers[current_idx + 1]
        next_min = Decimal(str(next_tier_obj.min_wager_bdt))
        next_tier = next_tier_obj.name
        remaining = max(ZERO_BDT, (next_min - total_wagered).quantize(TWO_PLACES))
        span = next_min - current_min
        if span > ZERO_BDT:
            earned = max(ZERO_BDT, total_wagered - current_min)
            ratio = min(Decimal("1"), earned / span)
            progress_pct = int((ratio * Decimal("100")).quantize(Decimal("1")))
        else:
            progress_pct = 100

    return VipStatusResponse(
        currentTier=user.vip_tier,
        totalWageredBDT=float(total_wagered),
        vipProgressPercent=progress_pct,
        nextTier=next_tier,
        remainingWagerBDT=float(remaining),
        tiers=tiers,
    )


# ---------------------------------------------------------------------------
# KYC
# ---------------------------------------------------------------------------


def get_kyc_status(user: User) -> KycStatusResponse:
    return KycStatusResponse(
        kycStatus=user.kyc_status,
        message=_KYC_MESSAGES[user.kyc_status],
    )


async def submit_kyc(
    db: AsyncSession,
    user: User,
    payload: KycSubmitRequest,
) -> KycStatusResponse:
    if user.kyc_status in (KycStatus.PENDING, KycStatus.VERIFIED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"KYC verification is already {user.kyc_status.value}.",
        )

    now = _utc_now()
    masked_doc = _mask_document_number(payload.document_number)

    user.kyc_status = KycStatus.PENDING
    user.updated_at = now

    db.add(
        Notification(
            id=uuid.uuid4(),
            user_id=user.id,
            title="KYC Verification Submitted",
            message=(
                f"Your {payload.document_type.upper()} document ({masked_doc}) "
                "has been received and is under review (24-48 hours)."
            ),
            category=NotificationCategory.SYSTEM,
            is_read=False,
            created_at=now,
        )
    )
    await db.commit()
    await db.refresh(user)

    return KycStatusResponse(
        kycStatus=user.kyc_status,
        message=_KYC_MESSAGES[user.kyc_status],
    )


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


async def list_notifications(
    db: AsyncSession,
    user_id: uuid.UUID,
    limit: int = 30,
) -> list[NotificationResponse]:
    safe_limit = max(1, min(100, limit))
    rows = (
        await db.execute(
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(safe_limit)
        )
    ).scalars().all()
    return [_serialize_notification(n) for n in rows]


async def mark_notification_read(
    db: AsyncSession,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> NotificationResponse:
    notif = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
    )
    if notif is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )

    if not notif.is_read:
        notif.is_read = True
        await db.commit()
        await db.refresh(notif)

    return _serialize_notification(notif)


async def mark_all_notifications_read(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> int:
    result = await db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True)
    )
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


# ---------------------------------------------------------------------------
# Support Tickets
# ---------------------------------------------------------------------------


async def create_support_ticket(
    db: AsyncSession,
    user_id: uuid.UUID,
    payload: CreateSupportTicketRequest,
) -> SupportTicketResponse:
    now = _utc_now()
    ticket_code = f"BN-SUP-{secrets.token_hex(4).upper()}"
    derived_subject = (
        payload.subject.strip()
        if payload.subject and payload.subject.strip()
        else _TOPIC_DEFAULT_SUBJECTS[payload.topic]
    )

    ticket = SupportTicket(
        id=uuid.uuid4(),
        ticket_code=ticket_code,
        user_id=user_id,
        topic=payload.topic,
        message=payload.message,
        status=SupportTicketStatus.OPEN,
        created_at=now,
        updated_at=now,
    )
    notif = Notification(
        id=uuid.uuid4(),
        user_id=user_id,
        title=f"Support Ticket Created ({ticket_code})",
        message=f'A human specialist has received your "{derived_subject}" request.',
        category=NotificationCategory.SYSTEM,
        is_read=False,
        created_at=now,
    )
    db.add_all([ticket, notif])
    await db.commit()
    await db.refresh(ticket)

    return _serialize_ticket(ticket, subject_override=derived_subject)


async def list_support_tickets(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> list[SupportTicketResponse]:
    rows = (
        await db.execute(
            select(SupportTicket)
            .where(SupportTicket.user_id == user_id)
            .order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc())
        )
    ).scalars().all()
    return [_serialize_ticket(t) for t in rows]
