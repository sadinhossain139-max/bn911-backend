from __future__ import annotations

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.models import User
from app.schemas.session import (
    GameSessionResponse,
    LaunchSessionRequest,
    SandboxBetRequest,
)
from app.schemas.wallet import WalletMutationResponse
from app.services.game_session_service import launch_game_session, sandbox_play_round

router = APIRouter(prefix="/games", tags=["game-sessions"])


@router.post(
    "/{slug}/session",
    response_model=GameSessionResponse,
    status_code=status.HTTP_200_OK,
)
async def create_session(
    slug: str,
    payload: LaunchSessionRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> GameSessionResponse:
    device = payload.device if payload is not None else "desktop"
    return await launch_game_session(db, redis, current_user, slug, device=device)


@router.post(
    "/sandbox-bet",
    response_model=WalletMutationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_sandbox_bet(
    payload: SandboxBetRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> WalletMutationResponse:
    return await sandbox_play_round(
        db,
        redis,
        current_user,
        payload.game_slug,
        payload.amount_bdt,
    )
