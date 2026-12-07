from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import User
from app.schemas.engagement import KycStatusResponse, KycSubmitRequest
from app.services.engagement_service import get_kyc_status, submit_kyc

router = APIRouter(prefix="/kyc", tags=["kyc"])


@router.get(
    "/status",
    response_model=KycStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def read_kyc_status(
    current_user: User = Depends(get_current_user),
) -> KycStatusResponse:
    return get_kyc_status(current_user)


@router.post(
    "/submit",
    response_model=KycStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def post_kyc_submit(
    payload: KycSubmitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> KycStatusResponse:
    return await submit_kyc(db, current_user, payload)
