from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import secrets
import uuid

from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import RedisClient, RedisKeys
from app.models import (
    Game,
    GameCategory,
    Notification,
    NotificationCategory,
    RebateClaim,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
    VipTierName,
    Wallet,
)
from app.schemas.rebate import (
    RebateClaimResponse,
    RebateHistoryItem,
    RebateSummaryResponse,
)
from app.services.wallet_service import _serialize_balance

BD_TZ = timezone(timedelta(hours=6))
TWO_PLACES = Decimal("0.01")
ZERO_BDT = Decimal("0.00")

VIP_REBATE_RATES: dict[VipTierName, Decimal] = {
    VipTierName.BRONZE: Decimal("0.50"),
    VipTierName.SILVER: Decimal("0.70"),
    VipTierName.GOLD: Decimal("0.90"),
    VipTierName.PLATINUM: Decimal("1.10"),
    VipTierName.DIAMOND: Decimal("1.30"),
}


def _q(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _today_bd() -> date:
    return datetime.now(BD_TZ).date()


def _bucket_for_game(game: Game | None, game_slug: str | None) -> str:
    slug_lower = (game_slug or "").lower()
    if "fish" in slug_lower:
        return "fish"
    if "poker" in slug_lower or "teen" in slug_lower or "andar" in slug_lower:
        return "poker"
    if game is None:
        return "slot"
    if game.category == GameCategory.SLOTS:
        return "slot"
    if game.category == GameCategory.LIVE_CASINO:
        return "live"
    if game.category == GameCategory.SPORTS:
        return "sports"
    if game.category in (GameCategory.CRASH, GameCategory.CASINO):
        return "poker"
    return "slot"


async def _compute_rebate_state(
    db: AsyncSession,
    user: User,
) -> tuple[
    date,
    Decimal,
    dict[str, Decimal],
    list[RebateClaim],
]:
    today_bd = _today_bd()
    start_bd = datetime(
        today_bd.year, today_bd.month, today_bd.day, tzinfo=BD_TZ
    ).astimezone(timezone.utc)
    # Widen query floor by 1 day for SQLite naive timestamp compatibility, then filter accurately in BD TZ.
    sql_floor = start_bd - timedelta(days=1)

    bet_rows = (
        await db.execute(
            select(Transaction).where(
                Transaction.user_id == user.id,
                Transaction.type == TransactionType.BET,
                Transaction.status == TransactionStatus.COMPLETED,
                Transaction.created_at >= sql_floor,
            )
        )
    ).scalars().all()

    today_bets = [
        tx for tx in bet_rows if _ensure_utc(tx.created_at).astimezone(BD_TZ).date() == today_bd
    ]

    slugs = {tx.game_slug for tx in today_bets if tx.game_slug}
    games_by_slug: dict[str, Game] = {}
    if slugs:
        game_rows = (
            await db.execute(select(Game).where(Game.slug.in_(slugs)))
        ).scalars().all()
        games_by_slug = {g.slug: g for g in game_rows}

    wagers: dict[str, Decimal] = {
        "slot": ZERO_BDT,
        "live": ZERO_BDT,
        "sports": ZERO_BDT,
        "poker": ZERO_BDT,
        "fish": ZERO_BDT,
    }
    for tx in today_bets:
        game = games_by_slug.get(tx.game_slug or "")
        bucket = _bucket_for_game(game, tx.game_slug)
        wagers[bucket] += Decimal(str(tx.amount_bdt))

    rate_percent = VIP_REBATE_RATES.get(user.vip_tier, Decimal("0.50"))
    earned: dict[str, Decimal] = {
        k: _q((v * rate_percent) / Decimal("100")) for k, v in wagers.items()
    }

    history_rows = list(
        (
            await db.execute(
                select(RebateClaim)
                .where(RebateClaim.user_id == user.id)
                .order_by(desc(RebateClaim.rebate_date), desc(RebateClaim.created_at))
                .limit(30)
            )
        ).scalars().all()
    )

    claimed_today: dict[str, Decimal] = {
        "slot": ZERO_BDT,
        "live": ZERO_BDT,
        "sports": ZERO_BDT,
        "poker": ZERO_BDT,
        "fish": ZERO_BDT,
    }
    for row in history_rows:
        if row.rebate_date == today_bd:
            claimed_today["slot"] += Decimal(str(row.slot_bdt))
            claimed_today["live"] += Decimal(str(row.live_bdt))
            claimed_today["sports"] += Decimal(str(row.sports_bdt))
            claimed_today["poker"] += Decimal(str(row.poker_bdt))
            claimed_today["fish"] += Decimal(str(row.fish_bdt))

    claimable: dict[str, Decimal] = {
        k: _q(max(ZERO_BDT, earned[k] - claimed_today[k])) for k in earned
    }
    return today_bd, rate_percent, claimable, history_rows


def _build_rebate_summary(
    *,
    today_bd: date,
    vip_tier: VipTierName,
    rate_percent: Decimal,
    claimable: dict[str, Decimal],
    history_rows: list[RebateClaim],
) -> RebateSummaryResponse:
    total = _q(sum(claimable.values(), ZERO_BDT))
    return RebateSummaryResponse(
        date=today_bd,
        timezoneLabel="GMT + 6",
        vipTier=vip_tier,
        rebateRatePercent=float(rate_percent),
        slotBDT=float(claimable["slot"]),
        liveBDT=float(claimable["live"]),
        sportsBDT=float(claimable["sports"]),
        pokerBDT=float(claimable["poker"]),
        fishBDT=float(claimable["fish"]),
        totalBDT=float(total),
        canClaim=total > ZERO_BDT,
        history=[
            RebateHistoryItem(
                id=str(item.id),
                rebateDate=item.rebate_date,
                slotBDT=float(_q(Decimal(str(item.slot_bdt)))),
                liveBDT=float(_q(Decimal(str(item.live_bdt)))),
                sportsBDT=float(_q(Decimal(str(item.sports_bdt)))),
                pokerBDT=float(_q(Decimal(str(item.poker_bdt)))),
                fishBDT=float(_q(Decimal(str(item.fish_bdt)))),
                totalBDT=float(_q(Decimal(str(item.total_bdt)))),
                createdAt=_ensure_utc(item.created_at),
            )
            for item in history_rows
        ],
    )


async def get_rebate_summary(
    db: AsyncSession,
    user: User,
) -> RebateSummaryResponse:
    today_bd, rate_percent, claimable, history_rows = await _compute_rebate_state(
        db, user
    )
    return _build_rebate_summary(
        today_bd=today_bd,
        vip_tier=user.vip_tier,
        rate_percent=rate_percent,
        claimable=claimable,
        history_rows=history_rows,
    )


async def claim_daily_rebate(
    db: AsyncSession,
    redis: RedisClient,
    user: User,
) -> RebateClaimResponse:
    wallet = await db.scalar(
        select(Wallet).where(Wallet.user_id == user.id).with_for_update()
    )
    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Player wallet not found.",
        )

    today_bd, rate_percent, claimable, _ = await _compute_rebate_state(db, user)
    total = _q(sum(claimable.values(), ZERO_BDT))
    if total <= ZERO_BDT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="এই মুহূর্তে ক্লেইম করার মতো রিবেট বোনাস নেই। গেম খেলার পর আবার চেষ্টা করুন।",
        )

    now = datetime.now(timezone.utc)
    before = _q(Decimal(str(wallet.available_bdt)))
    after = _q(before + total)
    wallet.available_bdt = after
    wallet.updated_at = now

    tx_id = uuid.uuid4()
    tx = Transaction(
        id=tx_id,
        user_id=user.id,
        type=TransactionType.BONUS,
        amount_bdt=total,
        balance_before_bdt=before,
        balance_after_bdt=after,
        status=TransactionStatus.COMPLETED,
        reference=f"BN-REB-{secrets.token_hex(4).upper()}",
        note=f"Daily Rebate Claim ({today_bd.isoformat()})",
        created_at=now,
    )
    claim = RebateClaim(
        id=uuid.uuid4(),
        user_id=user.id,
        rebate_date=today_bd,
        slot_bdt=claimable["slot"],
        live_bdt=claimable["live"],
        sports_bdt=claimable["sports"],
        poker_bdt=claimable["poker"],
        fish_bdt=claimable["fish"],
        total_bdt=total,
        transaction_id=tx_id,
        created_at=now,
    )
    notification = Notification(
        id=uuid.uuid4(),
        user_id=user.id,
        title="রিবেট বোনাস ক্লেইম সম্পন্ন!",
        message=f"আজকের ৳{total:,.2f} রিবেট আপনার মেইন ওয়ালেটে যুক্ত হয়েছে।",
        category=NotificationCategory.PROMO,
        is_read=False,
        created_at=now,
    )
    db.add_all([tx, claim, notification])
    await db.commit()
    await db.refresh(wallet)

    await redis.delete(RedisKeys.balance(str(user.id)))

    updated_summary = await get_rebate_summary(db, user)
    return RebateClaimResponse(
        claimedBDT=float(total),
        message=f"৳{total:,.2f} রিবেট সফলভাবে ক্লেইম হয়েছে!",
        balance=_serialize_balance(wallet),
        summary=updated_summary,
    )
