from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import TransactionType, User
from app.schemas.auth import UserProfileResponse
from app.schemas.profile import (
    BetHistoryResponse,
    ChangeLoginPasswordRequest,
    ChangeLoginPasswordResponse,
    PersonalReportResponse,
    SetWithdrawPasswordRequest,
    SetWithdrawPasswordResponse,
    UpdateProfileRequest,
    VerificationConfirmRequest,
    VerificationSendRequest,
    VerificationSendResponse,
)
from app.services.profile_service import (
    change_login_password,
    confirm_verification_code,
    get_bet_history,
    get_personal_report,
    send_verification_code,
    set_withdraw_password,
    update_my_profile,
)

router = APIRouter(prefix="/profile", tags=["profile"])

_ALLOWED_BET_HISTORY_TYPES: dict[str, TransactionType] = {
    "bet": TransactionType.BET,
    "win": TransactionType.WIN,
    "rollback": TransactionType.ROLLBACK,
}


@router.patch(
    "/me",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_my_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserProfileResponse:
    return await update_my_profile(db, current_user, payload)


@router.post(
    "/withdraw-password",
    response_model=SetWithdrawPasswordResponse,
    status_code=status.HTTP_200_OK,
)
async def upsert_withdraw_password(
    payload: SetWithdrawPasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SetWithdrawPasswordResponse:
    return await set_withdraw_password(db, current_user, payload)


@router.post(
    "/change-password",
    response_model=ChangeLoginPasswordResponse,
    status_code=status.HTTP_200_OK,
)
async def update_login_password(
    payload: ChangeLoginPasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChangeLoginPasswordResponse:
    return await change_login_password(db, current_user, payload)


@router.post(
    "/verification/send",
    response_model=VerificationSendResponse,
    status_code=status.HTTP_200_OK,
)
async def request_verification_code(
    payload: VerificationSendRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> VerificationSendResponse:
    return await send_verification_code(db, redis, current_user, payload)


@router.post(
    "/verification/confirm",
    response_model=UserProfileResponse,
    status_code=status.HTTP_200_OK,
)
async def verify_contact_code(
    payload: VerificationConfirmRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> UserProfileResponse:
    return await confirm_verification_code(db, redis, current_user, payload)


@router.get(
    "/personal-report",
    response_model=PersonalReportResponse,
    status_code=status.HTTP_200_OK,
)
async def read_personal_report(
    range_key: Literal["today", "yesterday", "7d", "custom"] = Query(
        default="today", alias="range"
    ),
    start_date: date | None = Query(default=None, alias="startDate"),
    end_date: date | None = Query(default=None, alias="endDate"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PersonalReportResponse:
    return await get_personal_report(
        db,
        current_user.id,
        range_key=range_key,
        start_date=start_date,
        end_date=end_date,
    )


@router.get(
    "/bet-history",
    response_model=BetHistoryResponse,
    status_code=status.HTTP_200_OK,
)
async def read_bet_history(
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    page_size_camel: int | None = Query(default=None, alias="pageSize", ge=1, le=100),
    tx_type: str = Query(default="all", alias="type"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BetHistoryResponse:
    normalized_type = tx_type.strip().lower()
    parsed_type: TransactionType | None = None
    if normalized_type != "all":
        parsed_type = _ALLOWED_BET_HISTORY_TYPES.get(normalized_type)
        if parsed_type is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid bet history type filter: {tx_type}",
            )

    effective_page_size = page_size_camel or page_size or 15
    return await get_bet_history(
        db,
        current_user.id,
        tx_type=parsed_type,
        page=page,
        page_size=effective_page_size,
    )
