from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis, require_admin
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import TransactionStatus, TransactionType
from app.schemas.admin_cms import (
    AdminApproveTransactionRequest,
    AdminOverviewResponse,
    AdminPaginatedTransactionsResponse,
    AdminPaginatedUsersResponse,
    AdminRejectTransactionRequest,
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
from app.schemas.wallet import WalletMutationResponse
from app.services.admin_cms_service import (
    create_banner,
    create_notice,
    create_payment_channel,
    delete_banner,
    delete_notice,
    delete_payment_channel,
    get_admin_overview,
    list_admin_transactions,
    list_admin_users,
    list_all_banners,
    list_all_notices,
    list_all_payment_channels,
    update_banner,
    update_notice,
    update_payment_channel,
)
from app.services.wallet_service import (
    admin_approve_transaction,
    admin_reject_transaction,
)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


@router.get(
    "/overview",
    response_model=AdminOverviewResponse,
    status_code=status.HTTP_200_OK,
)
async def read_admin_overview(
    db: AsyncSession = Depends(get_db),
) -> AdminOverviewResponse:
    return await get_admin_overview(db)


# ---------------------------------------------------------------------------
# Payment Channels (bKash & Nagad)
# ---------------------------------------------------------------------------


@router.get(
    "/payment-channels",
    response_model=list[PaymentChannelResponse],
    status_code=status.HTTP_200_OK,
)
async def admin_list_payment_channels(
    db: AsyncSession = Depends(get_db),
) -> list[PaymentChannelResponse]:
    return await list_all_payment_channels(db)


@router.post(
    "/payment-channels",
    response_model=PaymentChannelResponse,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_payment_channel(
    payload: PaymentChannelCreateRequest,
    db: AsyncSession = Depends(get_db),
) -> PaymentChannelResponse:
    return await create_payment_channel(db, payload)


@router.patch(
    "/payment-channels/{channel_id}",
    response_model=PaymentChannelResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_update_payment_channel(
    channel_id: uuid.UUID,
    payload: PaymentChannelUpdateRequest,
    db: AsyncSession = Depends(get_db),
) -> PaymentChannelResponse:
    return await update_payment_channel(db, channel_id, payload)


@router.delete(
    "/payment-channels/{channel_id}",
    response_model=DeleteResultResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_delete_payment_channel(
    channel_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> DeleteResultResponse:
    return await delete_payment_channel(db, channel_id)


# ---------------------------------------------------------------------------
# Deposits & Withdrawals Review Queue
# ---------------------------------------------------------------------------


@router.get(
    "/transactions",
    response_model=AdminPaginatedTransactionsResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_read_transactions(
    tx_type: str = Query(default="all", alias="type"),
    tx_status: str = Query(default="pending", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    page_size_camel: int | None = Query(default=None, alias="pageSize", ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> AdminPaginatedTransactionsResponse:
    parsed_type: TransactionType | None = None
    if tx_type != "all":
        try:
            parsed_type = TransactionType(tx_type)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid transaction type filter: {tx_type}",
            ) from exc

    parsed_status: TransactionStatus | None = None
    if tx_status != "all":
        try:
            parsed_status = TransactionStatus(tx_status)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid transaction status filter: {tx_status}",
            ) from exc

    effective_page_size = page_size_camel or page_size or 20
    return await list_admin_transactions(
        db,
        tx_type=parsed_type,
        tx_status=parsed_status,
        page=page,
        page_size=effective_page_size,
    )


@router.post(
    "/transactions/{tx_id}/approve",
    response_model=WalletMutationResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_approve_tx(
    tx_id: uuid.UUID,
    payload: AdminApproveTransactionRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletMutationResponse:
    return await admin_approve_transaction(
        db,
        redis,
        tx_id,
        admin_note=payload.admin_note if payload else None,
    )


@router.post(
    "/transactions/{tx_id}/reject",
    response_model=WalletMutationResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_reject_tx(
    tx_id: uuid.UUID,
    payload: AdminRejectTransactionRequest,
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletMutationResponse:
    return await admin_reject_transaction(
        db,
        redis,
        tx_id,
        reason=payload.reason,
    )


# ---------------------------------------------------------------------------
# Site Notices CMS
# ---------------------------------------------------------------------------


@router.get(
    "/notices",
    response_model=list[SiteNoticeResponse],
    status_code=status.HTTP_200_OK,
)
async def admin_list_notices(
    db: AsyncSession = Depends(get_db),
) -> list[SiteNoticeResponse]:
    return await list_all_notices(db)


@router.post(
    "/notices",
    response_model=SiteNoticeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_notice(
    payload: SiteNoticeCreateRequest,
    db: AsyncSession = Depends(get_db),
) -> SiteNoticeResponse:
    return await create_notice(db, payload)


@router.patch(
    "/notices/{notice_id}",
    response_model=SiteNoticeResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_update_notice(
    notice_id: uuid.UUID,
    payload: SiteNoticeUpdateRequest,
    db: AsyncSession = Depends(get_db),
) -> SiteNoticeResponse:
    return await update_notice(db, notice_id, payload)


@router.delete(
    "/notices/{notice_id}",
    response_model=DeleteResultResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_delete_notice(
    notice_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> DeleteResultResponse:
    return await delete_notice(db, notice_id)


# ---------------------------------------------------------------------------
# Hero Banners CMS
# ---------------------------------------------------------------------------


@router.get(
    "/banners",
    response_model=list[HeroBannerResponse],
    status_code=status.HTTP_200_OK,
)
async def admin_list_banners(
    db: AsyncSession = Depends(get_db),
) -> list[HeroBannerResponse]:
    return await list_all_banners(db)


@router.post(
    "/banners",
    response_model=HeroBannerResponse,
    status_code=status.HTTP_201_CREATED,
)
async def admin_create_banner(
    payload: HeroBannerCreateRequest,
    db: AsyncSession = Depends(get_db),
) -> HeroBannerResponse:
    return await create_banner(db, payload)


@router.patch(
    "/banners/{banner_id}",
    response_model=HeroBannerResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_update_banner(
    banner_id: uuid.UUID,
    payload: HeroBannerUpdateRequest,
    db: AsyncSession = Depends(get_db),
) -> HeroBannerResponse:
    return await update_banner(db, banner_id, payload)


@router.delete(
    "/banners/{banner_id}",
    response_model=DeleteResultResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_delete_banner(
    banner_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> DeleteResultResponse:
    return await delete_banner(db, banner_id)


# ---------------------------------------------------------------------------
# Users Directory
# ---------------------------------------------------------------------------


@router.get(
    "/users",
    response_model=AdminPaginatedUsersResponse,
    status_code=status.HTTP_200_OK,
)
async def admin_read_users(
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    page_size_camel: int | None = Query(default=None, alias="pageSize", ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> AdminPaginatedUsersResponse:
    effective_page_size = page_size_camel or page_size or 20
    return await list_admin_users(
        db,
        search=search,
        page=page,
        page_size=effective_page_size,
    )
