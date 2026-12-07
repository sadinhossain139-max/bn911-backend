from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import User
from app.schemas.engagement import CreateSupportTicketRequest, SupportTicketResponse
from app.services.engagement_service import (
    create_support_ticket,
    list_support_tickets,
)

router = APIRouter(prefix="/support", tags=["support"])


@router.post(
    "/tickets",
    response_model=SupportTicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_support_ticket(
    payload: CreateSupportTicketRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SupportTicketResponse:
    return await create_support_ticket(db, current_user.id, payload)


@router.get(
    "/tickets",
    response_model=list[SupportTicketResponse],
    status_code=status.HTTP_200_OK,
)
async def read_support_tickets(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SupportTicketResponse]:
    return await list_support_tickets(db, current_user.id)
