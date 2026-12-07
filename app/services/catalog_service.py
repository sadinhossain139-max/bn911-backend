from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redis import RedisClient, RedisKeys
from app.models import (
    CrashRound,
    Game,
    GameCategory,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
)
from app.schemas.catalog import (
    CrashBetResponse,
    CrashRoundResponse,
    GameResponse,
    HeroSlideResponse,
    JackpotPoolResponse,
    LiveWinnerResponse,
    PaginatedGamesResponse,
    ProviderResponse,
)

TWO_PLACES = Decimal("0.01")
INITIAL_JACKPOT_BDT = Decimal("18452900.00")

PROVIDERS_CACHE_KEY = "bn911:providers"
HERO_SLIDES_CACHE_KEY = "bn911:hero_slides"

_DEFAULT_HERO_SLIDES: list[dict[str, str]] = [
    {
        "id": "hero-welcome-bdt",
        "badge": "WELCOME OFFER • 100% MATCH",
        "title": "Welcome Deposit Match up to ৳25,000",
        "subtitle": (
            "Start with a transparent 15x wagering requirement across slots and crash titles. "
            "Deposit via bKash, Nagad, or Rocket in BDT."
        ),
        "ctaLabel": "View Offer Terms",
        "ctaHref": "/promotions",
        "theme": "cyan",
    },
    {
        "id": "hero-aviator-arena",
        "badge": "SHARED MULTIPLAYER ARENA",
        "title": "Aviator Live Crash Rounds",
        "subtitle": (
            "Watch synchronized multiplier curves in real time with live bet feeds, "
            "round history, and server-verified BDT settlement."
        ),
        "ctaLabel": "Enter Crash Arena",
        "ctaHref": "/crash",
        "theme": "violet",
    },
    {
        "id": "hero-vip-gold",
        "badge": "BN911 VIP CLUB",
        "title": "Weekly Cashback & Higher BDT Limits",
        "subtitle": (
            "Progress from Bronze to Diamond through regular play to unlock up to "
            "12% weekly cashback and priority withdrawal lanes."
        ),
        "ctaLabel": "Explore VIP Tiers",
        "ctaHref": "/vip",
        "theme": "gold",
    },
]

_BASELINE_WINNERS: list[dict[str, object]] = [
    {"id": "win-b01", "playerMasked": "rah***91", "gameTitle": "Super Ace", "gameSlug": "super-ace", "betBDT": 500.0, "payoutBDT": 14250.0, "multiplier": 28.5},
    {"id": "win-b02", "playerMasked": "tan***bd", "gameTitle": "Aviator", "gameSlug": "aviator", "betBDT": 1200.0, "payoutBDT": 9840.0, "multiplier": 8.2},
    {"id": "win-b03", "playerMasked": "far***24", "gameTitle": "Gates of Olympus", "gameSlug": "gates-of-olympus", "betBDT": 400.0, "payoutBDT": 22400.0, "multiplier": 56.0},
    {"id": "win-b04", "playerMasked": "naf***88", "gameTitle": "Crazy Time", "gameSlug": "crazy-time", "betBDT": 1000.0, "payoutBDT": 18000.0, "multiplier": 18.0},
    {"id": "win-b05", "playerMasked": "sak***07", "gameTitle": "Fortune Gems", "gameSlug": "fortune-gems", "betBDT": 300.0, "payoutBDT": 4500.0, "multiplier": 15.0},
    {"id": "win-b06", "playerMasked": "meh***52", "gameTitle": "Lightning Roulette", "gameSlug": "lightning-roulette", "betBDT": 500.0, "payoutBDT": 25000.0, "multiplier": 50.0},
    {"id": "win-b07", "playerMasked": "ari***19", "gameTitle": "Mines Pro", "gameSlug": "mines-pro", "betBDT": 800.0, "payoutBDT": 6160.0, "multiplier": 7.7},
    {"id": "win-b08", "playerMasked": "zay***63", "gameTitle": "Sweet Bonanza", "gameSlug": "sweet-bonanza", "betBDT": 250.0, "payoutBDT": 8750.0, "multiplier": 35.0},
]

_BASELINE_CRASH_BETS: list[dict[str, object]] = [
    {"id": "cb-01", "playerMasked": "rah***91", "betBDT": 2500.0, "cashoutMultiplier": 2.40, "payoutBDT": 6000.0, "status": "cashed_out"},
    {"id": "cb-02", "playerMasked": "tan***bd", "betBDT": 1500.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-03", "playerMasked": "far***24", "betBDT": 5000.0, "cashoutMultiplier": 1.85, "payoutBDT": 9250.0, "status": "cashed_out"},
    {"id": "cb-04", "playerMasked": "naf***88", "betBDT": 800.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-05", "playerMasked": "sak***07", "betBDT": 1000.0, "cashoutMultiplier": None, "payoutBDT": 0.0, "status": "busted"},
    {"id": "cb-06", "playerMasked": "meh***52", "betBDT": 3000.0, "cashoutMultiplier": 3.10, "payoutBDT": 9300.0, "status": "cashed_out"},
    {"id": "cb-07", "playerMasked": "ari***19", "betBDT": 500.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-08", "playerMasked": "zay***63", "betBDT": 2000.0, "cashoutMultiplier": 1.50, "payoutBDT": 3000.0, "status": "cashed_out"},
    {"id": "cb-09", "playerMasked": "ima***45", "betBDT": 1200.0, "cashoutMultiplier": None, "payoutBDT": 0.0, "status": "busted"},
    {"id": "cb-10", "playerMasked": "tas***71", "betBDT": 4000.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-11", "playerMasked": "sho***30", "betBDT": 600.0, "cashoutMultiplier": 4.25, "payoutBDT": 2550.0, "status": "cashed_out"},
    {"id": "cb-12", "playerMasked": "rif***12", "betBDT": 750.0, "cashoutMultiplier": None, "payoutBDT": 0.0, "status": "busted"},
    {"id": "cb-13", "playerMasked": "sum***84", "betBDT": 1800.0, "cashoutMultiplier": 2.00, "payoutBDT": 3600.0, "status": "cashed_out"},
    {"id": "cb-14", "playerMasked": "kab***09", "betBDT": 3500.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-15", "playerMasked": "nus***66", "betBDT": 900.0, "cashoutMultiplier": None, "payoutBDT": 0.0, "status": "busted"},
    {"id": "cb-16", "playerMasked": "jah***37", "betBDT": 1100.0, "cashoutMultiplier": 1.65, "payoutBDT": 1815.0, "status": "cashed_out"},
    {"id": "cb-17", "playerMasked": "ash***21", "betBDT": 2200.0, "cashoutMultiplier": None, "payoutBDT": None, "status": "active"},
    {"id": "cb-18", "playerMasked": "fah***58", "betBDT": 400.0, "cashoutMultiplier": None, "payoutBDT": 0.0, "status": "busted"},
]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def mask_username(username: str) -> str:
    clean = username.strip()
    if len(clean) <= 3:
        return f"{clean[:1]}***"
    return f"{clean[:3]}***{clean[-2:]}"


def serialize_game(game: Game) -> GameResponse:
    settings = get_settings()
    launch_url = (
        f"/mock-frame/{game.slug}"
        if settings.softaggregator_mode == "sandbox"
        else f"/game/{game.slug}"
    )
    return GameResponse(
        id=str(game.id),
        slug=game.slug,
        title=game.title,
        provider=game.provider_name,
        providerSlug=game.provider_slug,
        category=game.category.value if hasattr(game.category, "value") else str(game.category),
        thumbnailUrl=game.thumbnail_url,
        accentColor=game.accent_color,
        rtp=float(game.rtp),
        volatility=game.volatility.value if hasattr(game.volatility, "value") else str(game.volatility),
        badge=game.badge.value if game.badge is not None else None,
        isFeatured=game.is_featured,
        isPopular=game.is_popular,
        minBetBDT=float(game.min_bet_bdt),
        maxBetBDT=float(game.max_bet_bdt),
        launchUrl=launch_url,
        description=game.description,
        rulesSummary=game.rules_summary,
    )


async def list_games(
    db: AsyncSession,
    *,
    category: str = "all",
    provider: str | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 15,
) -> PaginatedGamesResponse:
    safe_page = max(1, page)
    safe_page_size = max(1, min(50, page_size))

    conditions = [Game.is_active.is_(True)]

    cat_clean = category.strip().lower()
    if cat_clean and cat_clean != "all":
        try:
            conditions.append(Game.category == GameCategory(cat_clean))
        except ValueError:
            return PaginatedGamesResponse(
                items=[],
                total=0,
                page=1,
                pageSize=safe_page_size,
                totalPages=1,
            )

    if provider and provider.strip() and provider.strip().lower() != "all":
        prov_clean = provider.strip().lower()
        conditions.append(
            or_(
                func.lower(Game.provider_slug) == prov_clean,
                func.lower(Game.provider_name) == prov_clean,
            )
        )

    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        conditions.append(
            or_(
                func.lower(Game.title).like(pattern),
                func.lower(Game.provider_name).like(pattern),
                func.lower(Game.slug).like(pattern),
            )
        )

    total = int(await db.scalar(select(func.count(Game.id)).where(*conditions)) or 0)
    total_pages = max(1, math.ceil(total / safe_page_size))
    clamped_page = min(safe_page, total_pages)
    offset = (clamped_page - 1) * safe_page_size

    rows = (
        await db.execute(
            select(Game)
            .where(*conditions)
            .order_by(Game.is_featured.desc(), Game.is_popular.desc(), Game.title.asc())
            .offset(offset)
            .limit(safe_page_size)
        )
    ).scalars().all()

    return PaginatedGamesResponse(
        items=[serialize_game(g) for g in rows],
        total=total,
        page=clamped_page,
        pageSize=safe_page_size,
        totalPages=total_pages,
    )


async def get_game_by_slug(db: AsyncSession, slug: str) -> GameResponse | None:
    game = await db.scalar(
        select(Game).where(Game.slug == slug, Game.is_active.is_(True))
    )
    return serialize_game(game) if game is not None else None


async def get_related_games(
    db: AsyncSession,
    slug: str,
    limit: int = 6,
) -> list[GameResponse]:
    safe_limit = max(1, min(12, limit))
    current = await db.scalar(
        select(Game).where(Game.slug == slug, Game.is_active.is_(True))
    )
    if current is None:
        rows = (
            await db.execute(
                select(Game)
                .where(Game.is_active.is_(True))
                .order_by(Game.is_popular.desc(), Game.title.asc())
                .limit(safe_limit)
            )
        ).scalars().all()
        return [serialize_game(g) for g in rows]

    all_others = (
        await db.execute(
            select(Game)
            .where(Game.is_active.is_(True), Game.slug != slug)
            .order_by(Game.is_popular.desc(), Game.is_featured.desc(), Game.title.asc())
        )
    ).scalars().all()

    same_cat = [g for g in all_others if g.category == current.category]
    same_prov = [
        g
        for g in all_others
        if g.category != current.category and g.provider_slug == current.provider_slug
    ]
    rest = [
        g
        for g in all_others
        if g.category != current.category and g.provider_slug != current.provider_slug
    ]

    ordered = (same_cat + same_prov + rest)[:safe_limit]
    return [serialize_game(g) for g in ordered]


async def list_providers(
    db: AsyncSession,
    redis: RedisClient,
) -> list[ProviderResponse]:
    cached = await redis.get_json(PROVIDERS_CACHE_KEY)
    if isinstance(cached, list):
        return [ProviderResponse.model_validate(item) for item in cached]

    rows = (
        await db.execute(
            select(
                Game.provider_slug,
                Game.provider_name,
                func.count(Game.id).label("game_count"),
            )
            .where(Game.is_active.is_(True))
            .group_by(Game.provider_slug, Game.provider_name)
            .order_by(func.count(Game.id).desc(), Game.provider_name.asc())
        )
    ).all()

    providers = [
        ProviderResponse(
            id=f"prov-{row.provider_slug}",
            slug=row.provider_slug,
            name=row.provider_name,
            gameCount=int(row.game_count),
        )
        for row in rows
    ]

    await redis.set_json(
        PROVIDERS_CACHE_KEY,
        [p.model_dump(by_alias=True) for p in providers],
        ttl_seconds=300,
    )
    return providers


async def get_hero_slides(redis: RedisClient) -> list[HeroSlideResponse]:
    cached = await redis.get_json(HERO_SLIDES_CACHE_KEY)
    if isinstance(cached, list):
        return [HeroSlideResponse.model_validate(item) for item in cached]

    slides = [HeroSlideResponse.model_validate(s) for s in _DEFAULT_HERO_SLIDES]
    await redis.set_json(
        HERO_SLIDES_CACHE_KEY,
        [s.model_dump(by_alias=True) for s in slides],
        ttl_seconds=600,
    )
    return slides


async def get_jackpot_pool(redis: RedisClient) -> JackpotPoolResponse:
    cached = await redis.get_json(RedisKeys.JACKPOT)
    if isinstance(cached, dict) and "amountBDT" in cached:
        return JackpotPoolResponse.model_validate(cached)

    resp = JackpotPoolResponse(
        amountBDT=float(INITIAL_JACKPOT_BDT),
        currency="BDT",
        updatedAt=_utc_now().isoformat(),
    )
    await redis.set_json(RedisKeys.JACKPOT, resp.model_dump(by_alias=True))
    return resp


async def increment_jackpot_pool(
    redis: RedisClient,
    contribution_bdt: Decimal,
) -> JackpotPoolResponse:
    """Safely increment the Redis-cached BDT progressive jackpot pool."""
    current = await get_jackpot_pool(redis)
    delta = contribution_bdt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if delta <= Decimal("0.00"):
        return current

    updated_amount = (Decimal(str(current.amount_bdt)) + delta).quantize(
        TWO_PLACES, rounding=ROUND_HALF_UP
    )
    resp = JackpotPoolResponse(
        amountBDT=float(updated_amount),
        currency="BDT",
        updatedAt=_utc_now().isoformat(),
    )
    await redis.set_json(RedisKeys.JACKPOT, resp.model_dump(by_alias=True))
    return resp


async def get_live_winners(
    db: AsyncSession,
    redis: RedisClient,
    limit: int = 16,
) -> list[LiveWinnerResponse]:
    cached = await redis.get_json(RedisKeys.WINNERS)
    if isinstance(cached, list):
        return [LiveWinnerResponse.model_validate(item) for item in cached[:limit]]

    # Pull recent real settled wins from DB and mask usernames for privacy
    rows = (
        await db.execute(
            select(Transaction, User.username, Game.title)
            .join(User, User.id == Transaction.user_id)
            .outerjoin(Game, Game.slug == Transaction.game_slug)
            .where(
                Transaction.type == TransactionType.WIN,
                Transaction.status == TransactionStatus.COMPLETED,
                Transaction.amount_bdt > Decimal("0.00"),
            )
            .order_by(Transaction.created_at.desc())
            .limit(limit)
        )
    ).all()

    winners: list[LiveWinnerResponse] = []
    for tx, username, game_title in rows:
        payout = float(tx.amount_bdt)
        est_bet = max(10.0, round(payout / 4.0, 2))
        winners.append(
            LiveWinnerResponse(
                id=str(tx.id),
                playerMasked=mask_username(username),
                gameTitle=game_title or (tx.game_slug or "BN911 Game"),
                gameSlug=tx.game_slug or "super-ace",
                betBDT=est_bet,
                payoutBDT=payout,
                multiplier=round(payout / est_bet, 2),
                timestamp=_ensure_utc(tx.created_at).isoformat(),
            )
        )

    now_iso = _utc_now().isoformat()
    for base in _BASELINE_WINNERS:
        if len(winners) >= limit:
            break
        winners.append(
            LiveWinnerResponse.model_validate({**base, "timestamp": now_iso})
        )

    await redis.set_json(
        RedisKeys.WINNERS,
        [w.model_dump(by_alias=True) for w in winners],
        ttl_seconds=30,
    )
    return winners[:limit]


async def record_live_winner(
    redis: RedisClient,
    *,
    username: str,
    game_title: str,
    game_slug: str,
    bet_bdt: Decimal,
    payout_bdt: Decimal,
) -> None:
    """Push a notable settled win into the Redis live winners ticker cache."""
    if payout_bdt <= Decimal("0.00"):
        return
    safe_bet = bet_bdt if bet_bdt > Decimal("0.00") else Decimal("10.00")
    mult = float((payout_bdt / safe_bet).quantize(TWO_PLACES, rounding=ROUND_HALF_UP))
    entry = LiveWinnerResponse(
        id=f"win-{uuid.uuid4().hex[:8]}",
        playerMasked=mask_username(username),
        gameTitle=game_title,
        gameSlug=game_slug,
        betBDT=float(safe_bet.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)),
        payoutBDT=float(payout_bdt.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)),
        multiplier=mult,
        timestamp=_utc_now().isoformat(),
    )
    existing = await redis.get_json(RedisKeys.WINNERS)
    items = existing if isinstance(existing, list) else []
    updated = [entry.model_dump(by_alias=True), *items][:20]
    await redis.set_json(RedisKeys.WINNERS, updated, ttl_seconds=30)


async def get_crash_history(
    db: AsyncSession,
    redis: RedisClient,
    limit: int = 20,
) -> list[CrashRoundResponse]:
    cached = await redis.get_json(RedisKeys.CRASH_HISTORY)
    if isinstance(cached, list) and len(cached) > 0:
        return [CrashRoundResponse.model_validate(item) for item in cached[:limit]]

    rows = (
        await db.execute(
            select(CrashRound)
            .order_by(CrashRound.round_number.desc())
            .limit(limit)
        )
    ).scalars().all()

    rounds = [
        CrashRoundResponse(
            id=str(r.id),
            roundNumber=int(r.round_number),
            multiplier=float(r.multiplier),
            timestamp=_ensure_utc(r.created_at).isoformat(),
        )
        for r in rows
    ]

    if rounds:
        await redis.set_json(
            RedisKeys.CRASH_HISTORY,
            [r.model_dump(by_alias=True) for r in rounds],
            ttl_seconds=15,
        )
    return rounds


async def get_crash_live_bets(redis: RedisClient) -> list[CrashBetResponse]:
    cached = await redis.get_json(RedisKeys.CRASH_BETS)
    if isinstance(cached, list):
        return [CrashBetResponse.model_validate(item) for item in cached]

    bets = [CrashBetResponse.model_validate(item) for item in _BASELINE_CRASH_BETS]
    await redis.set_json(
        RedisKeys.CRASH_BETS,
        [b.model_dump(by_alias=True) for b in bets],
        ttl_seconds=10,
    )
    return bets


async def record_crash_round(
    db: AsyncSession,
    redis: RedisClient,
    *,
    round_number: int,
    multiplier: Decimal,
    provider_round_id: str,
) -> CrashRoundResponse:
    """Persist a newly settled shared crash round and invalidate Redis history cache."""
    now = _utc_now()
    row = CrashRound(
        id=uuid.uuid4(),
        round_number=round_number,
        multiplier=multiplier.quantize(TWO_PLACES, rounding=ROUND_HALF_UP),
        provider_round_id=provider_round_id,
        created_at=now,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    await redis.delete(RedisKeys.CRASH_HISTORY)
    return CrashRoundResponse(
        id=str(row.id),
        roundNumber=int(row.round_number),
        multiplier=float(row.multiplier),
        timestamp=_ensure_utc(row.created_at).isoformat(),
    )
