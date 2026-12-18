from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.catalog import GameResponse, PaginatedGamesResponse
from app.services.catalog_service import (
    get_game_by_slug,
    get_related_games,
    list_games,
)

router = APIRouter(prefix="/games", tags=["games"])


@router.get(
    "",
    response_model=PaginatedGamesResponse,
    status_code=status.HTTP_200_OK,
)
async def read_games(
    category: str = Query(default="all"),
    provider: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    page_size_camel: int | None = Query(default=None, alias="pageSize", ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> PaginatedGamesResponse:
    effective_page_size = page_size_camel or page_size or 15
    return await list_games(
        db,
        category=category,
        provider=provider,
        search=search,
        page=page,
        page_size=effective_page_size,
    )


@router.get(
    "/{slug}",
    response_model=GameResponse,
    status_code=status.HTTP_200_OK,
)
async def read_game_detail(
    slug: str,
    db: AsyncSession = Depends(get_db),
) -> GameResponse:
    game = await get_game_by_slug(db, slug)
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Game "{slug}" not found.',
        )
    return game


@router.get(
    "/{slug}/related",
    response_model=list[GameResponse],
    status_code=status.HTTP_200_OK,
)
async def read_related_games(
    slug: str,
    limit: int = Query(default=6, ge=1, le=12),
    db: AsyncSession = Depends(get_db),
) -> list[GameResponse]:
    return await get_related_games(db, slug, limit=limit)
