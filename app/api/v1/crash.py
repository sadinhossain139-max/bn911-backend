from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.core.database import get_db
from app.core.redis import RedisClient
from app.schemas.catalog import (
    CrashBetResponse,
    CrashRoundResponse,
    CrashSnapshotResponse,
)
from app.services.catalog_service import get_crash_history, get_crash_live_bets

router = APIRouter(prefix="/crash", tags=["crash"])


@router.get(
    "/history",
    response_model=list[CrashRoundResponse],
    status_code=status.HTTP_200_OK,
)
async def read_crash_history(
    limit: int = Query(default=20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> list[CrashRoundResponse]:
    return await get_crash_history(db, redis, limit=limit)


@router.get(
    "/live-bets",
    response_model=list[CrashBetResponse],
    status_code=status.HTTP_200_OK,
)
async def read_crash_live_bets(
    redis: RedisClient = Depends(get_redis),
) -> list[CrashBetResponse]:
    return await get_crash_live_bets(redis)


@router.get("/stream", status_code=status.HTTP_200_OK)
async def stream_crash_arena(
    request: Request,
    interval_seconds: float = Query(default=3.0, ge=0.1, le=30.0),
    max_events: int | None = Query(default=None, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> StreamingResponse:
    """Server-Sent Events stream publishing live Crash Arena snapshots."""

    async def event_generator() -> AsyncIterator[str]:
        sent = 0
        while True:
            if await request.is_disconnected():
                break

            rounds = await get_crash_history(db, redis, limit=20)
            live_bets = await get_crash_live_bets(redis)
            snapshot = CrashSnapshotResponse(
                rounds=rounds,
                liveBets=live_bets,
                serverTime=datetime.now(timezone.utc).isoformat(),
            )
            payload_json = snapshot.model_dump_json(by_alias=True)
            yield f"event: crash_snapshot\ndata: {payload_json}\n\n"

            sent += 1
            if max_events is not None and sent >= max_events:
                break

            await asyncio.sleep(interval_seconds)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
