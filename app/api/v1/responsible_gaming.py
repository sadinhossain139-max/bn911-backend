from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import User
from app.schemas.responsible_gaming import (
    CoolingOffRequest,
    ResponsibleGamingSettingsResponse,
    ResponsibleGamingUsageResponse,
    SelfExclusionRequest,
    UpdateLimitsRequest,
)
from app.services.rg_service import (
    activate_cooling_off,
    activate_self_exclusion,
    get_or_create_rg_settings,
    get_rg_usage,
    serialize_rg_settings,
    update_limits,
)

router = APIRouter(prefix="/responsible-gaming", tags=["responsible-gaming"])


@router.get(
    "",
    response_model=ResponsibleGamingSettingsResponse,
    status_code=status.HTTP_200_OK,
)
async def read_rg_settings(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ResponsibleGamingSettingsResponse:
    rg = await get_or_create_rg_settings(db, current_user.id)
    return serialize_rg_settings(rg)


@router.get(
    "/usage",
    response_model=ResponsibleGamingUsageResponse,
    status_code=status.HTTP_200_OK,
)
async def read_rg_usage(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ResponsibleGamingUsageResponse:
    return await get_rg_usage(db, current_user.id)


@router.patch(
    "/limits",
    response_model=ResponsibleGamingSettingsResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_rg_limits(
    payload: UpdateLimitsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ResponsibleGamingSettingsResponse:
    return await update_limits(db, current_user.id, payload)


@router.post(
    "/cooling-off",
    response_model=ResponsibleGamingSettingsResponse,
    status_code=status.HTTP_200_OK,
)
async def post_cooling_off(
    payload: CoolingOffRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> ResponsibleGamingSettingsResponse:
    return await activate_cooling_off(db, current_user.id, payload, redis=redis)


@router.post(
    "/self-exclude",
    response_model=ResponsibleGamingSettingsResponse,
    status_code=status.HTTP_200_OK,
)
async def post_self_exclude(
    payload: SelfExclusionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> ResponsibleGamingSettingsResponse:
    return await activate_self_exclusion(db, current_user.id, payload, redis=redis)
