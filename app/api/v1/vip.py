from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import User
from app.schemas.engagement import VipStatusResponse, VipTierResponse
from app.services.engagement_service import get_user_vip_status, list_vip_tiers

router = APIRouter(prefix="/vip", tags=["vip"])


@router.get(
    "/tiers",
    response_model=list[VipTierResponse],
    status_code=status.HTTP_200_OK,
)
async def read_vip_tiers(
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> list[VipTierResponse]:
    return await list_vip_tiers(db, redis)


@router.get(
    "/me",
    response_model=VipStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def read_my_vip_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> VipStatusResponse:
    return await get_user_vip_status(db, redis, current_user)
