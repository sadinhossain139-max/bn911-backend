from __future__ import annotations

from datetime import date
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import TransactionStatus, TransactionType, User
from app.schemas.admin_cms import PaymentChannelResponse
from app.schemas.wallet import (
    CreateEWalletRequest,
    DepositRequest,
    EWalletListResponse,
    PaginatedTransactionsResponse,
    UserEWalletResponse,
    WalletBalanceResponse,
    WalletMutationResponse,
    WithdrawRequest,
)
from app.services.admin_cms_service import list_active_payment_channels
from app.services.wallet_service import (
    create_deposit,
    create_user_ewallet,
    create_withdraw,
    delete_user_ewallet,
    get_paginated_transactions,
    get_wallet_balance,
    list_user_ewallets,
)

router = APIRouter(prefix="/wallet", tags=["wallet"])


@router.get(
    "/payment-channels",
    response_model=list[PaymentChannelResponse],
    status_code=status.HTTP_200_OK,
)
async def read_active_payment_channels(
    db: AsyncSession = Depends(get_db),
) -> list[PaymentChannelResponse]:
    return await list_active_payment_channels(db)


@router.get(
    "/ewallets",
    response_model=EWalletListResponse,
    status_code=status.HTTP_200_OK,
)
async def read_my_ewallets(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EWalletListResponse:
    return await list_user_ewallets(db, current_user.id)


@router.post(
    "/ewallets",
    response_model=UserEWalletResponse,
    status_code=status.HTTP_201_CREATED,
)
async def link_my_ewallet(
    payload: CreateEWalletRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserEWalletResponse:
    return await create_user_ewallet(db, current_user.id, payload)


@router.delete(
    "/ewallets/{ewallet_id}",
    status_code=status.HTTP_200_OK,
)
async def unlink_my_ewallet(
    ewallet_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    return await delete_user_ewallet(db, current_user.id, ewallet_id)


@router.get(
    "/balance",
    response_model=WalletBalanceResponse,
    status_code=status.HTTP_200_OK,
)
async def read_wallet_balance(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletBalanceResponse:
    return await get_wallet_balance(db, redis, current_user.id)


@router.get(
    "/transactions",
    response_model=PaginatedTransactionsResponse,
    status_code=status.HTTP_200_OK,
)
async def read_wallet_transactions(
    tx_type: str = Query(default="all", alias="type"),
    tx_status: str = Query(default="all", alias="status"),
    date_range: Literal["today", "yesterday", "7d", "30d", "all"] | None = Query(
        default=None, alias="range"
    ),
    start_date: date | None = Query(default=None, alias="startDate"),
    end_date: date | None = Query(default=None, alias="endDate"),
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    page_size_camel: int | None = Query(default=None, alias="pageSize", ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedTransactionsResponse:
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

    effective_page_size = page_size_camel or page_size or 10

    return await get_paginated_transactions(
        db,
        current_user.id,
        tx_type=parsed_type,
        tx_status=parsed_status,
        date_range=date_range,
        start_date=start_date,
        end_date=end_date,
        page=page,
        page_size=effective_page_size,
    )


@router.post(
    "/deposit",
    response_model=WalletMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def deposit_bdt(
    payload: DepositRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletMutationResponse:
    return await create_deposit(
        db,
        redis,
        current_user.id,
        payload,
        idempotency_key=idempotency_key,
    )


@router.post(
    "/withdraw",
    response_model=WalletMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def withdraw_bdt(
    payload: WithdrawRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletMutationResponse:
    return await create_withdraw(
        db,
        redis,
        current_user.id,
        payload,
        idempotency_key=idempotency_key,
    )
