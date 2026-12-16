from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import User
from app.schemas.checkin import DailyCheckInClaimResponse, DailyCheckInStatusResponse
from app.schemas.rebate import RebateClaimResponse, RebateSummaryResponse
from app.services.checkin_service import claim_daily_checkin, get_daily_checkin_status
from app.services.rebate_service import claim_daily_rebate, get_rebate_summary

router = APIRouter(prefix="/rewards", tags=["rewards"])


@router.get(
    "/checkin",
    response_model=DailyCheckInStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def read_daily_checkin_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DailyCheckInStatusResponse:
    return await get_daily_checkin_status(db, current_user.id)


@router.post(
    "/checkin",
    response_model=DailyCheckInClaimResponse,
    status_code=status.HTTP_200_OK,
)
async def perform_daily_checkin(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> DailyCheckInClaimResponse:
    return await claim_daily_checkin(db, redis, current_user.id)


@router.get(
    "/rebate",
    response_model=RebateSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def read_daily_rebate(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RebateSummaryResponse:
    return await get_rebate_summary(db, current_user)


@router.post(
    "/rebate/claim",
    response_model=RebateClaimResponse,
    status_code=status.HTTP_200_OK,
)
async def claim_rebate_bonus(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> RebateClaimResponse:
    return await claim_daily_rebate(db, redis, current_user)
