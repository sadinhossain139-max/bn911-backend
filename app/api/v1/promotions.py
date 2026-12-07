from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import User
from app.schemas.engagement import PromotionResponse, UserPromotionResponse
from app.services.engagement_service import (
    claim_promotion,
    list_promotions,
    list_user_promotions,
)

router = APIRouter(prefix="/promotions", tags=["promotions"])


@router.get(
    "",
    response_model=list[PromotionResponse],
    status_code=status.HTTP_200_OK,
)
async def read_promotions(
    db: AsyncSession = Depends(get_db),
) -> list[PromotionResponse]:
    return await list_promotions(db)


@router.get(
    "/my",
    response_model=list[UserPromotionResponse],
    status_code=status.HTTP_200_OK,
)
async def read_my_promotions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[UserPromotionResponse]:
    return await list_user_promotions(db, current_user.id)


@router.post(
    "/{slug}/claim",
    response_model=UserPromotionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def claim_promo(
    slug: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserPromotionResponse:
    return await claim_promotion(db, current_user.id, slug)
