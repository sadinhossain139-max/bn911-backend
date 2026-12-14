from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    HeroBanner,
    PaymentChannel,
    SiteNotice,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
    Wallet,
)
from app.schemas.admin_cms import (
    AdminOverviewResponse,
    AdminPaginatedTransactionsResponse,
    AdminPaginatedUsersResponse,
    AdminTransactionResponse,
    AdminUserResponse,
    DeleteResultResponse,
    HeroBannerCreateRequest,
    HeroBannerResponse,
    HeroBannerUpdateRequest,
    PaymentChannelCreateRequest,
    PaymentChannelResponse,
    PaymentChannelUpdateRequest,
    SiteNoticeCreateRequest,
    SiteNoticeResponse,
    SiteNoticeUpdateRequest,
)

TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return _utc_now()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _q(value: Decimal | None) -> float:
    dec = Decimal(str(value if value is not None else ZERO_BDT)).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )
    return float(dec)


def _serialize_channel(ch: PaymentChannel) -> PaymentChannelResponse:
    return PaymentChannelResponse(
        id=str(ch.id),
        method=ch.method,  # type: ignore[arg-type]
        label=ch.label,
        accountNumber=ch.account_number,
        accountType=ch.account_type,  # type: ignore[arg-type]
        instructionBn=ch.instruction_bn,
        minDepositBDT=_q(ch.min_deposit_bdt),
        maxDepositBDT=_q(ch.max_deposit_bdt),
        isActive=ch.is_active,
        sortOrder=ch.sort_order,
        updatedAt=_ensure_utc(ch.updated_at),
    )


def _serialize_notice(notice: SiteNotice) -> SiteNoticeResponse:
    return SiteNoticeResponse(
        id=str(notice.id),
        title=notice.title,
        body=notice.body,
        imageUrl=notice.image_url,
        badge=notice.badge,
        ctaLabel=notice.cta_label,
        ctaHref=notice.cta_href,
        isActive=notice.is_active,
        sortOrder=notice.sort_order,
        createdAt=_ensure_utc(notice.created_at),
        updatedAt=_ensure_utc(notice.updated_at),
    )


def _serialize_banner(banner: HeroBanner) -> HeroBannerResponse:
    return HeroBannerResponse(
        id=str(banner.id),
        title=banner.title,
        subtitle=banner.subtitle,
        imageUrl=banner.image_url,
        ctaHref=banner.cta_href,
        isActive=banner.is_active,
        sortOrder=banner.sort_order,
        updatedAt=_ensure_utc(banner.updated_at),
    )


# ---------------------------------------------------------------------------
# Public Read Helpers
# ---------------------------------------------------------------------------


async def list_active_payment_channels(
    db: AsyncSession,
) -> list[PaymentChannelResponse]:
    rows = (
        await db.execute(
            select(PaymentChannel)
            .where(PaymentChannel.is_active.is_(True))
            .order_by(PaymentChannel.sort_order.asc(), PaymentChannel.updated_at.desc())
        )
    ).scalars().all()
    return [_serialize_channel(ch) for ch in rows]


async def list_active_notices(db: AsyncSession) -> list[SiteNoticeResponse]:
    rows = (
        await db.execute(
            select(SiteNotice)
            .where(SiteNotice.is_active.is_(True))
            .order_by(SiteNotice.sort_order.asc(), SiteNotice.created_at.desc())
        )
    ).scalars().all()
    return [_serialize_notice(n) for n in rows]


async def list_active_banners(db: AsyncSession) -> list[HeroBannerResponse]:
    rows = (
        await db.execute(
            select(HeroBanner)
            .where(HeroBanner.is_active.is_(True))
            .order_by(HeroBanner.sort_order.asc(), HeroBanner.updated_at.desc())
        )
    ).scalars().all()
    return [_serialize_banner(b) for b in rows]


# ---------------------------------------------------------------------------
# Admin Overview
# ---------------------------------------------------------------------------


async def get_admin_overview(db: AsyncSession) -> AdminOverviewResponse:
    total_users = int(await db.scalar(select(func.count(User.id))) or 0)

    pending_deposits_count = int(
        await db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.type == TransactionType.DEPOSIT,
                Transaction.status == TransactionStatus.PENDING,
            )
        )
        or 0
    )
    pending_deposits_sum = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.type == TransactionType.DEPOSIT,
            Transaction.status == TransactionStatus.PENDING,
        )
    )

    pending_withdrawals_count = int(
        await db.scalar(
            select(func.count(Transaction.id)).where(
                Transaction.type == TransactionType.WITHDRAW,
                Transaction.status == TransactionStatus.PENDING,
            )
        )
        or 0
    )
    pending_withdrawals_sum = await db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_bdt), ZERO_BDT)).where(
            Transaction.type == TransactionType.WITHDRAW,
            Transaction.status == TransactionStatus.PENDING,
        )
    )

    active_channels = int(
        await db.scalar(
            select(func.count(PaymentChannel.id)).where(PaymentChannel.is_active.is_(True))
        )
        or 0
    )
    active_notices = int(
        await db.scalar(
            select(func.count(SiteNotice.id)).where(SiteNotice.is_active.is_(True))
        )
        or 0
    )
    active_banners = int(
        await db.scalar(
            select(func.count(HeroBanner.id)).where(HeroBanner.is_active.is_(True))
        )
        or 0
    )

    return AdminOverviewResponse(
        totalUsers=total_users,
        pendingDepositsCount=pending_deposits_count,
        pendingDepositsBDT=_q(pending_deposits_sum),
        pendingWithdrawalsCount=pending_withdrawals_count,
        pendingWithdrawalsBDT=_q(pending_withdrawals_sum),
        activePaymentChannelsCount=active_channels,
        activeNoticesCount=active_notices,
        activeBannersCount=active_banners,
    )


# ---------------------------------------------------------------------------
# Admin Payment Channels CRUD (strictly bKash & Nagad)
# ---------------------------------------------------------------------------


async def list_all_payment_channels(
    db: AsyncSession,
) -> list[PaymentChannelResponse]:
    rows = (
        await db.execute(
            select(PaymentChannel).order_by(
                PaymentChannel.sort_order.asc(), PaymentChannel.updated_at.desc()
            )
        )
    ).scalars().all()
    return [_serialize_channel(ch) for ch in rows]


async def create_payment_channel(
    db: AsyncSession,
    payload: PaymentChannelCreateRequest,
) -> PaymentChannelResponse:
    now = _utc_now()
    channel = PaymentChannel(
        id=uuid.uuid4(),
        method=payload.method,
        label=payload.label,
        account_number=payload.account_number,
        account_type=payload.account_type,
        instruction_bn=payload.instruction_bn,
        min_deposit_bdt=payload.min_deposit_bdt,
        max_deposit_bdt=payload.max_deposit_bdt,
        is_active=payload.is_active,
        sort_order=payload.sort_order,
        updated_at=now,
    )
    db.add(channel)
    await db.commit()
    await db.refresh(channel)
    return _serialize_channel(channel)


async def update_payment_channel(
    db: AsyncSession,
    channel_id: uuid.UUID,
    payload: PaymentChannelUpdateRequest,
) -> PaymentChannelResponse:
    channel = await db.scalar(
        select(PaymentChannel).where(PaymentChannel.id == channel_id)
    )
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment channel not found.",
        )

    fields = payload.model_fields_set
    new_min = (
        payload.min_deposit_bdt
        if "min_deposit_bdt" in fields and payload.min_deposit_bdt is not None
        else channel.min_deposit_bdt
    )
    new_max = (
        payload.max_deposit_bdt
        if "max_deposit_bdt" in fields and payload.max_deposit_bdt is not None
        else channel.max_deposit_bdt
    )
    if new_max < new_min:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="maxDepositBDT must be greater than or equal to minDepositBDT.",
        )

    if "method" in fields and payload.method is not None:
        channel.method = payload.method
    if "label" in fields and payload.label is not None:
        channel.label = payload.label
    if "account_number" in fields and payload.account_number is not None:
        channel.account_number = payload.account_number
    if "account_type" in fields and payload.account_type is not None:
        channel.account_type = payload.account_type
    if "instruction_bn" in fields and payload.instruction_bn is not None:
        channel.instruction_bn = payload.instruction_bn
    if "min_deposit_bdt" in fields and payload.min_deposit_bdt is not None:
        channel.min_deposit_bdt = payload.min_deposit_bdt
    if "max_deposit_bdt" in fields and payload.max_deposit_bdt is not None:
        channel.max_deposit_bdt = payload.max_deposit_bdt
    if "is_active" in fields and payload.is_active is not None:
        channel.is_active = payload.is_active
    if "sort_order" in fields and payload.sort_order is not None:
        channel.sort_order = payload.sort_order

    channel.updated_at = _utc_now()
    await db.commit()
    await db.refresh(channel)
    return _serialize_channel(channel)


async def delete_payment_channel(
    db: AsyncSession,
    channel_id: uuid.UUID,
) -> DeleteResultResponse:
    channel = await db.scalar(
        select(PaymentChannel).where(PaymentChannel.id == channel_id)
    )
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment channel not found.",
        )
    await db.delete(channel)
    await db.commit()
    return DeleteResultResponse(deleted=True, id=str(channel_id))


# ---------------------------------------------------------------------------
# Admin Site Notices CRUD
# ---------------------------------------------------------------------------


async def list_all_notices(db: AsyncSession) -> list[SiteNoticeResponse]:
    rows = (
        await db.execute(
            select(SiteNotice).order_by(
                SiteNotice.sort_order.asc(), SiteNotice.created_at.desc()
            )
        )
    ).scalars().all()
    return [_serialize_notice(n) for n in rows]


async def create_notice(
    db: AsyncSession,
    payload: SiteNoticeCreateRequest,
) -> SiteNoticeResponse:
    now = _utc_now()
    notice = SiteNotice(
        id=uuid.uuid4(),
        title=payload.title,
        body=payload.body,
        image_url=payload.image_url.strip() if payload.image_url else None,
        badge=payload.badge.strip() if payload.badge else None,
        cta_label=payload.cta_label.strip() if payload.cta_label else None,
        cta_href=payload.cta_href.strip() if payload.cta_href else None,
        is_active=payload.is_active,
        sort_order=payload.sort_order,
        created_at=now,
        updated_at=now,
    )
    db.add(notice)
    await db.commit()
    await db.refresh(notice)
    return _serialize_notice(notice)


async def update_notice(
    db: AsyncSession,
    notice_id: uuid.UUID,
    payload: SiteNoticeUpdateRequest,
) -> SiteNoticeResponse:
    notice = await db.scalar(select(SiteNotice).where(SiteNotice.id == notice_id))
    if notice is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notice not found.",
        )

    fields = payload.model_fields_set
    if "title" in fields and payload.title is not None:
        notice.title = payload.title.strip()
    if "body" in fields and payload.body is not None:
        notice.body = payload.body.strip()
    if "image_url" in fields:
        notice.image_url = payload.image_url.strip() if payload.image_url else None
    if "badge" in fields:
        notice.badge = payload.badge.strip() if payload.badge else None
    if "cta_label" in fields:
        notice.cta_label = payload.cta_label.strip() if payload.cta_label else None
    if "cta_href" in fields:
        notice.cta_href = payload.cta_href.strip() if payload.cta_href else None
    if "is_active" in fields and payload.is_active is not None:
        notice.is_active = payload.is_active
    if "sort_order" in fields and payload.sort_order is not None:
        notice.sort_order = payload.sort_order

    notice.updated_at = _utc_now()
    await db.commit()
    await db.refresh(notice)
    return _serialize_notice(notice)


async def delete_notice(
    db: AsyncSession,
    notice_id: uuid.UUID,
) -> DeleteResultResponse:
    notice = await db.scalar(select(SiteNotice).where(SiteNotice.id == notice_id))
    if notice is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notice not found.",
        )
    await db.delete(notice)
    await db.commit()
    return DeleteResultResponse(deleted=True, id=str(notice_id))


# ---------------------------------------------------------------------------
# Admin Hero Banners CRUD
# ---------------------------------------------------------------------------


async def list_all_banners(db: AsyncSession) -> list[HeroBannerResponse]:
    rows = (
        await db.execute(
            select(HeroBanner).order_by(
                HeroBanner.sort_order.asc(), HeroBanner.updated_at.desc()
            )
        )
    ).scalars().all()
    return [_serialize_banner(b) for b in rows]


async def create_banner(
    db: AsyncSession,
    payload: HeroBannerCreateRequest,
) -> HeroBannerResponse:
    now = _utc_now()
    banner = HeroBanner(
        id=uuid.uuid4(),
        title=payload.title,
        subtitle=payload.subtitle.strip() if payload.subtitle else None,
        image_url=payload.image_url,
        cta_href=payload.cta_href,
        is_active=payload.is_active,
        sort_order=payload.sort_order,
        updated_at=now,
    )
    db.add(banner)
    await db.commit()
    await db.refresh(banner)
    return _serialize_banner(banner)


async def update_banner(
    db: AsyncSession,
    banner_id: uuid.UUID,
    payload: HeroBannerUpdateRequest,
) -> HeroBannerResponse:
    banner = await db.scalar(select(HeroBanner).where(HeroBanner.id == banner_id))
    if banner is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Banner not found.",
        )

    fields = payload.model_fields_set
    if "title" in fields and payload.title is not None:
        banner.title = payload.title.strip()
    if "subtitle" in fields:
        banner.subtitle = payload.subtitle.strip() if payload.subtitle else None
    if "image_url" in fields and payload.image_url is not None:
        banner.image_url = payload.image_url.strip()
    if "cta_href" in fields and payload.cta_href is not None:
        banner.cta_href = payload.cta_href.strip()
    if "is_active" in fields and payload.is_active is not None:
        banner.is_active = payload.is_active
    if "sort_order" in fields and payload.sort_order is not None:
        banner.sort_order = payload.sort_order

    banner.updated_at = _utc_now()
    await db.commit()
    await db.refresh(banner)
    return _serialize_banner(banner)


async def delete_banner(
    db: AsyncSession,
    banner_id: uuid.UUID,
) -> DeleteResultResponse:
    banner = await db.scalar(select(HeroBanner).where(HeroBanner.id == banner_id))
    if banner is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Banner not found.",
        )
    await db.delete(banner)
    await db.commit()
    return DeleteResultResponse(deleted=True, id=str(banner_id))


# ---------------------------------------------------------------------------
# Admin Transactions & Users Queries
# ---------------------------------------------------------------------------


async def list_admin_transactions(
    db: AsyncSession,
    *,
    tx_type: TransactionType | None = None,
    tx_status: TransactionStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminPaginatedTransactionsResponse:
    safe_page = max(1, page)
    safe_page_size = max(1, min(100, page_size))

    conditions = []
    if tx_type is not None:
        conditions.append(Transaction.type == tx_type)
    if tx_status is not None:
        conditions.append(Transaction.status == tx_status)

    total = int(
        await db.scalar(select(func.count(Transaction.id)).where(*conditions)) or 0
    )
    total_pages = max(1, math.ceil(total / safe_page_size))
    clamped_page = min(safe_page, total_pages)
    offset = (clamped_page - 1) * safe_page_size

    rows = (
        await db.execute(
            select(Transaction, User)
            .join(User, User.id == Transaction.user_id)
            .where(*conditions)
            .order_by(Transaction.created_at.desc(), Transaction.id.desc())
            .offset(offset)
            .limit(safe_page_size)
        )
    ).all()

    items = [
        AdminTransactionResponse(
            id=str(tx.id),
            userId=str(tx.user_id),
            username=usr.username,
            userPhone=usr.phone,
            type=tx.type,
            method=tx.method,
            amountBDT=_q(tx.amount_bdt),
            balanceBeforeBDT=_q(tx.balance_before_bdt),
            balanceAfterBDT=_q(tx.balance_after_bdt),
            status=tx.status,
            reference=tx.reference,
            senderAccount=tx.sender_account,
            externalTrxId=tx.external_trx_id,
            note=tx.note,
            createdAt=_ensure_utc(tx.created_at),
        )
        for tx, usr in rows
    ]

    return AdminPaginatedTransactionsResponse(
        items=items,
        total=total,
        page=clamped_page,
        pageSize=safe_page_size,
        totalPages=total_pages,
    )


async def list_admin_users(
    db: AsyncSession,
    *,
    search: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminPaginatedUsersResponse:
    safe_page = max(1, page)
    safe_page_size = max(1, min(100, page_size))

    conditions = []
    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        conditions.append(
            or_(
                func.lower(User.username).like(pattern),
                func.lower(func.coalesce(User.email, "")).like(pattern),
                func.lower(User.phone).like(pattern),
                func.lower(func.coalesce(User.account_number, "")).like(pattern),
                func.lower(func.coalesce(User.referral_code, "")).like(pattern),
            )
        )

    total = int(await db.scalar(select(func.count(User.id)).where(*conditions)) or 0)
    total_pages = max(1, math.ceil(total / safe_page_size))
    clamped_page = min(safe_page, total_pages)
    offset = (clamped_page - 1) * safe_page_size

    rows = (
        await db.execute(
            select(User, Wallet)
            .outerjoin(Wallet, Wallet.user_id == User.id)
            .where(*conditions)
            .order_by(User.created_at.desc(), User.id.desc())
            .offset(offset)
            .limit(safe_page_size)
        )
    ).all()

    items = [
        AdminUserResponse(
            id=str(usr.id),
            username=usr.username,
            displayName=usr.display_name,
            email=usr.email,
            phone=usr.phone,
            vipTier=usr.vip_tier,
            kycStatus=usr.kyc_status,
            isAdmin=usr.is_admin,
            isActive=usr.is_active,
            referralCode=usr.referral_code,
            availableBDT=_q(wallet.available_bdt if wallet else ZERO_BDT),
            bonusBDT=_q(wallet.bonus_bdt if wallet else ZERO_BDT),
            lockedBDT=_q(wallet.locked_bdt if wallet else ZERO_BDT),
            totalWageredBDT=_q(usr.total_wagered_bdt),
            createdAt=_ensure_utc(usr.created_at),
        )
        for usr, wallet in rows
    ]

    return AdminPaginatedUsersResponse(
        items=items,
        total=total,
        page=clamped_page,
        pageSize=safe_page_size,
        totalPages=total_pages,
    )
