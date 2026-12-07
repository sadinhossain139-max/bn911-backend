from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import secrets
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.integrations.softaggregator.client import SoftAggregatorClient
from app.models import Game, GameSession, GameSessionStatus, User
from app.schemas.session import GameSessionResponse
from app.schemas.wallet import WalletMutationResponse
from app.services.rg_service import assert_player_not_restricted
from app.services.wallet_service import apply_game_debit, get_wallet_balance

SESSION_TTL_SECONDS = 7200  # 2 hours


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def launch_game_session(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
    game_slug: str,
    *,
    device: str = "desktop",
) -> GameSessionResponse:
    """
    Launch an isolated SoftAggregator game session:
    1. Enforce Responsible Gaming restrictions (403 if cooling-off or self-excluded).
    2. Validate active game catalog entry.
    3. Mint a 32-byte URL-safe session_token (2h TTL) and request SoftAggregator launch URL.
    4. Persist GameSession in PostgreSQL and cache metadata in Redis (bn911:session:{token}).
    """
    await assert_player_not_restricted(db, user.id, action="Launching games")

    game = await db.scalar(
        select(Game).where(Game.slug == game_slug, Game.is_active.is_(True))
    )
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Game "{game_slug}" was not found or is currently unavailable.',
        )

    settings = get_settings()
    session_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=SESSION_TTL_SECONDS)

    homeurl = f"{settings.frontend_base_url.rstrip('/')}/game/{game.slug}"
    safe_device = "mobile" if device == "mobile" else "desktop"
    agg_client = SoftAggregatorClient(settings=settings)
    agg_result = await agg_client.launch_game(
        username=user.username,
        game_id=game.aggregator_game_id,
        game_slug=game.slug,
        session_token=session_token,
        currency="BDT",
        device=safe_device,
        lang="en",
        homeurl=homeurl,
    )

    session_row = GameSession(
        id=uuid.uuid4(),
        session_token=session_token,
        user_id=user.id,
        game_id=game.id,
        aggregator_session_id=agg_result["aggregator_session_id"],
        launch_url=agg_result["launch_url"],
        status=GameSessionStatus.ACTIVE,
        expires_at=expires_at,
        created_at=now,
    )
    db.add(session_row)
    await db.commit()
    await db.refresh(session_row)

    await redis.set_json(
        RedisKeys.session(session_token),
        {
            "session_id": str(session_row.id),
            "session_token": session_token,
            "user_id": str(user.id),
            "game_slug": game.slug,
            "aggregator_game_id": game.aggregator_game_id,
            "expires_at": expires_at.isoformat(),
        },
        ttl_seconds=SESSION_TTL_SECONDS,
    )

    balance = await get_wallet_balance(db, redis, user.id)
    return GameSessionResponse(
        sessionId=session_token,
        gameSlug=game.slug,
        launchUrl=session_row.launch_url,
        expiresAt=expires_at,
        serverBalanceBDT=balance.available_bdt,
    )


async def resolve_active_session(
    db: AsyncSession,
    redis: RedisClient,
    session_token: str,
) -> dict[str, Any] | None:
    """Resolve an active, non-expired game session from Redis (with PostgreSQL fallback)."""
    now = datetime.now(timezone.utc)
    cached = await redis.get_json(RedisKeys.session(session_token))
    if isinstance(cached, dict):
        exp_raw = cached.get("expires_at")
        if isinstance(exp_raw, str):
            try:
                exp_dt = _ensure_utc(datetime.fromisoformat(exp_raw))
                if exp_dt > now:
                    return cached
            except ValueError:
                pass
        await redis.delete(RedisKeys.session(session_token))

    row = await db.scalar(
        select(GameSession).where(GameSession.session_token == session_token)
    )
    if row is None or row.status != GameSessionStatus.ACTIVE:
        return None
    if _ensure_utc(row.expires_at) <= now:
        row.status = GameSessionStatus.EXPIRED
        await db.commit()
        return None

    game = await db.scalar(select(Game).where(Game.id == row.game_id))
    if game is None:
        return None

    remaining_ttl = max(1, int((_ensure_utc(row.expires_at) - now).total_seconds()))
    meta: dict[str, Any] = {
        "session_id": str(row.id),
        "session_token": row.session_token,
        "user_id": str(row.user_id),
        "game_slug": game.slug,
        "aggregator_game_id": game.aggregator_game_id,
        "expires_at": _ensure_utc(row.expires_at).isoformat(),
    }
    await redis.set_json(
        RedisKeys.session(session_token),
        meta,
        ttl_seconds=remaining_ttl,
    )
    return meta


async def sandbox_play_round(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
    game_slug: str,
    amount_bdt: Decimal,
) -> WalletMutationResponse:
    """
    Sandbox-only mock round endpoint for testing /mock-frame/[slug] against the real
    PostgreSQL ledger, RG limits, VIP wager rollup, and Redis balance cache.
    Strictly forbidden (403) when SOFTAGGREGATOR_MODE=live.
    """
    settings = get_settings()
    if settings.softaggregator_mode != "sandbox":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sandbox test bets are disabled in live SoftAggregator mode.",
        )

    game = await db.scalar(
        select(Game).where(Game.slug == game_slug, Game.is_active.is_(True))
    )
    if game is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f'Game "{game_slug}" was not found.',
        )

    if amount_bdt < game.min_bet_bdt or amount_bdt > game.max_bet_bdt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Stake for {game.title} must be between ৳{game.min_bet_bdt:,.2f} "
                f"and ৳{game.max_bet_bdt:,.2f}."
            ),
        )

    unique_id = uuid.uuid4().hex
    return await apply_game_debit(
        db,
        redis,
        user_id=user.id,
        amount_bdt=amount_bdt,
        idempotency_key=f"sa:sandbox:debit:{unique_id}",
        provider_round_id=f"sbx_rnd_{unique_id[:12]}",
        game_slug=game.slug,
        note=f"{game.title} sandbox round",
    )
