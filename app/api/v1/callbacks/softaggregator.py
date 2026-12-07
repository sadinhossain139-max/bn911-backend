from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_redis
from app.core.config import get_settings
from app.core.database import get_db
from app.core.redis import RedisClient
from app.integrations.softaggregator.security import (
    verify_softaggregator_get_callback,
)
from app.models import Game, Transaction, TransactionType, User
from app.services.rg_service import assert_player_not_restricted
from app.services.wallet_service import (
    InsufficientFundsError,
    apply_game_credit,
    apply_game_debit,
    apply_game_rollback,
    get_wallet_balance,
)

router = APIRouter(
    prefix="/callbacks/softaggregator",
    tags=["softaggregator-callbacks"],
)

PAISA_FACTOR = Decimal("100")
TWO_PLACES = Decimal("0.01")


def bdt_to_paisa(amount_bdt: Decimal) -> int:
    """Convert BDT Decimal to integer minor units (paisa) strictly via Decimal math."""
    quantized = amount_bdt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    return int((quantized * PAISA_FACTOR).to_integral_value(rounding=ROUND_HALF_UP))


def paisa_to_bdt(amount_paisa: int) -> Decimal:
    """Convert integer minor units (paisa) to quantized BDT Decimal strictly without floats."""
    return (Decimal(amount_paisa) / PAISA_FACTOR).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )


def _envelope(error: int, balance_paisa: int) -> dict[str, int]:
    return {"error": error, "balance": balance_paisa}


async def _resolve_user(db: AsyncSession, username_or_id: str) -> User | None:
    clean = username_or_id.strip()
    if not clean:
        return None
    user = await db.scalar(
        select(User).where(func.lower(User.username) == clean.lower())
    )
    if user is not None:
        return user
    try:
        uid = uuid.UUID(clean)
        return await db.scalar(select(User).where(User.id == uid))
    except ValueError:
        return None


async def _resolve_game_slug(db: AsyncSession, game_id: str | None) -> str:
    if not game_id:
        return "softaggregator"
    game = await db.scalar(
        select(Game).where(
            or_(Game.aggregator_game_id == game_id, Game.slug == game_id)
        )
    )
    return game.slug if game is not None else game_id


async def _available_paisa(
    db: AsyncSession,
    redis: RedisClient,
    user_id: uuid.UUID,
) -> int:
    bal = await get_wallet_balance(db, redis, user_id)
    return bdt_to_paisa(Decimal(str(bal.available_bdt)))


async def _find_original_debit_key(
    db: AsyncSession,
    user_id: uuid.UUID,
    call_id: str | None,
    round_id: str | None,
) -> str:
    if call_id:
        direct_key = f"sa:call:{call_id}"
        direct = await db.scalar(
            select(Transaction.idempotency_key).where(
                Transaction.user_id == user_id,
                Transaction.type == TransactionType.BET,
                Transaction.idempotency_key == direct_key,
            )
        )
        if direct:
            return direct

    if round_id:
        by_round = await db.scalar(
            select(Transaction.idempotency_key)
            .where(
                Transaction.user_id == user_id,
                Transaction.type == TransactionType.BET,
                Transaction.provider_round_id == round_id,
            )
            .order_by(Transaction.created_at.desc())
        )
        if by_round:
            return by_round

    return f"sa:call:{call_id or round_id or 'missing'}"


@router.get("", status_code=status.HTTP_200_OK)
async def softaggregator_seamless_callback(
    request: Request,
    username: str = Query(default=""),
    currency: str = Query(default="BDT"),
    action: str = Query(default=""),
    amount: int = Query(default=0),
    call_id: str | None = Query(default=None),
    round_id: str | None = Query(default=None),
    tx_type: str | None = Query(default=None, alias="type"),
    rb: int = Query(default=0),
    game_id: str | None = Query(default=None),
    timestamp: str = Query(default=""),
    key: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    redis: RedisClient = Depends(get_redis),
) -> dict[str, int]:
    """
    Official SoftAggregator seamless-wallet GET callback.
    Always returns HTTP 200 JSON: { "error": 0 | 1 | 2, "balance": <int paisa> }.
    Never rejects unknown `type` values; branches strictly on `action`.
    """
    settings = get_settings()

    # 1. Signature, timestamp replay window, and optional IP allowlist
    if not verify_softaggregator_get_callback(request, timestamp, key, settings):
        return _envelope(2, 0)

    # 2. Single-currency BDT enforcement
    if currency.strip().upper() != "BDT":
        return _envelope(2, 0)

    # 3. Resolve player by username or UUID
    user = await _resolve_user(db, username)
    if user is None or not user.is_active:
        return _envelope(2, 0)

    act = action.strip().lower()
    game_slug = await _resolve_game_slug(db, game_id)

    # 4a. Balance query
    if act == "balance":
        return _envelope(0, await _available_paisa(db, redis, user.id))

    # 4b. Debit (bet or rollback when rb == 1)
    if act == "debit":
        if not call_id:
            return _envelope(2, await _available_paisa(db, redis, user.id))

        if rb == 1:
            orig_key = await _find_original_debit_key(db, user.id, call_id, round_id)
            _, bal = await apply_game_rollback(
                db,
                redis,
                user_id=user.id,
                original_idempotency_key=orig_key,
                rollback_idempotency_key=f"sa:rb:{call_id}",
                provider_round_id=round_id,
                game_slug=game_slug,
            )
            return _envelope(0, bdt_to_paisa(Decimal(str(bal.available_bdt))))

        # Free spins (bonus_fs) or 0-amount debit: 0 deduction, still respect RG lock
        if tx_type == "bonus_fs" or amount == 0:
            try:
                await assert_player_not_restricted(db, user.id, action="Wagering")
            except HTTPException:
                return _envelope(2, await _available_paisa(db, redis, user.id))
            return _envelope(0, await _available_paisa(db, redis, user.id))

        if amount < 0:
            return _envelope(2, await _available_paisa(db, redis, user.id))

        try:
            mutation = await apply_game_debit(
                db,
                redis,
                user_id=user.id,
                amount_bdt=paisa_to_bdt(amount),
                idempotency_key=f"sa:call:{call_id}",
                provider_round_id=round_id or call_id,
                game_slug=game_slug,
                note=f"SoftAggregator debit ({game_slug}, type={tx_type or 'bet'})",
            )
            return _envelope(0, bdt_to_paisa(Decimal(str(mutation.balance.available_bdt))))
        except InsufficientFundsError:
            return _envelope(1, await _available_paisa(db, redis, user.id))
        except HTTPException:
            return _envelope(2, await _available_paisa(db, redis, user.id))

    # 4c. Credit (win / bonus / jackpot — unconditional even with no prior debit)
    if act == "credit":
        if not call_id or amount < 0:
            return _envelope(2, await _available_paisa(db, redis, user.id))

        if rb == 1:
            orig_key = await _find_original_debit_key(db, user.id, call_id, round_id)
            _, bal = await apply_game_rollback(
                db,
                redis,
                user_id=user.id,
                original_idempotency_key=orig_key,
                rollback_idempotency_key=f"sa:rb:{call_id}",
                provider_round_id=round_id,
                game_slug=game_slug,
            )
            return _envelope(0, bdt_to_paisa(Decimal(str(bal.available_bdt))))

        mutation = await apply_game_credit(
            db,
            redis,
            user_id=user.id,
            amount_bdt=paisa_to_bdt(amount),
            idempotency_key=f"sa:call:{call_id}",
            provider_round_id=round_id or call_id,
            game_slug=game_slug,
            note=f"SoftAggregator credit ({game_slug}, type={tx_type or 'win'})",
        )
        return _envelope(0, bdt_to_paisa(Decimal(str(mutation.balance.available_bdt))))

    # Unknown action
    return _envelope(2, await _available_paisa(db, redis, user.id))
