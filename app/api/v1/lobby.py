from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.schemas.catalog import (
    HeroSlideResponse,
    JackpotPoolResponse,
    LiveWinnerResponse,
    ProviderResponse,
)
from app.services.catalog_service import (
    get_hero_slides,
    get_jackpot_pool,
    get_live_winners,
    list_providers,
)

router = APIRouter(tags=["lobby"])


@router.get(
    "/providers",
    response_model=list[ProviderResponse],
    status_code=status.HTTP_200_OK,
)
async def read_providers(
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> list[ProviderResponse]:
    return await list_providers(db, redis)


@router.get(
    "/lobby/hero-slides",
    response_model=list[HeroSlideResponse],
    status_code=status.HTTP_200_OK,
)
async def read_hero_slides(
    redis: RedisClient = Depends(get_redis),
) -> list[HeroSlideResponse]:
    return await get_hero_slides(redis)


@router.get(
    "/lobby/live-winners",
    response_model=list[LiveWinnerResponse],
    status_code=status.HTTP_200_OK,
)
async def read_live_winners(
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> list[LiveWinnerResponse]:
    return await get_live_winners(db, redis)


@router.get(
    "/lobby/jackpot",
    response_model=JackpotPoolResponse,
    status_code=status.HTTP_200_OK,
)
async def read_jackpot_pool(
    redis: RedisClient = Depends(get_redis),
) -> JackpotPoolResponse:
    return await get_jackpot_pool(redis)
