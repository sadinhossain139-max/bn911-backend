from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import User
from app.schemas.referral import ReferralSummaryResponse
from app.services.referral_service import get_referral_summary

router = APIRouter(prefix="/referral", tags=["referral"])


@router.get(
    "/me",
    response_model=ReferralSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def read_my_referral_summary(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReferralSummaryResponse:
    return await get_referral_summary(db, current_user)
