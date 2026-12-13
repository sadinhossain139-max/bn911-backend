from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.admin_cms import HeroBannerResponse, SiteNoticeResponse
from app.services.admin_cms_service import list_active_banners, list_active_notices

router = APIRouter(prefix="/cms", tags=["cms"])


@router.get(
    "/notices",
    response_model=list[SiteNoticeResponse],
    status_code=status.HTTP_200_OK,
)
async def read_active_notices(
    db: AsyncSession = Depends(get_db),
) -> list[SiteNoticeResponse]:
    return await list_active_notices(db)


@router.get(
    "/banners",
    response_model=list[HeroBannerResponse],
    status_code=status.HTTP_200_OK,
)
async def read_active_banners(
    db: AsyncSession = Depends(get_db),
) -> list[HeroBannerResponse]:
    return await list_active_banners(db)
