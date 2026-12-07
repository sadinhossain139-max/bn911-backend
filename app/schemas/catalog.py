from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class _CatalogBase(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class GameResponse(_CatalogBase):
    """CamelCase game payload aligned 1:1 with frontend Game."""

    id: str
    slug: str
    title: str
    provider: str
    provider_slug: str = Field(alias="providerSlug")
    category: str
    thumbnail_url: str = Field(alias="thumbnailUrl")
    accent_color: str = Field(alias="accentColor")
    rtp: float
    volatility: str
    badge: str | None = None
    is_featured: bool = Field(alias="isFeatured")
    is_popular: bool = Field(alias="isPopular")
    min_bet_bdt: float = Field(alias="minBetBDT")
    max_bet_bdt: float = Field(alias="maxBetBDT")
    launch_url: str = Field(alias="launchUrl")
    description: str
    rules_summary: str = Field(alias="rulesSummary")


class PaginatedGamesResponse(_CatalogBase):
    items: list[GameResponse]
    total: int
    page: int
    page_size: int = Field(alias="pageSize")
    total_pages: int = Field(alias="totalPages")


class ProviderResponse(_CatalogBase):
    id: str
    slug: str
    name: str
    game_count: int = Field(alias="gameCount")


class HeroSlideResponse(_CatalogBase):
    id: str
    badge: str
    title: str
    subtitle: str
    cta_label: str = Field(alias="ctaLabel")
    cta_href: str = Field(alias="ctaHref")
    theme: Literal["cyan", "gold", "violet"]


class LiveWinnerResponse(_CatalogBase):
    id: str
    player_masked: str = Field(alias="playerMasked")
    game_title: str = Field(alias="gameTitle")
    game_slug: str = Field(alias="gameSlug")
    bet_bdt: float = Field(alias="betBDT")
    payout_bdt: float = Field(alias="payoutBDT")
    multiplier: float
    timestamp: str


class JackpotPoolResponse(_CatalogBase):
    amount_bdt: float = Field(alias="amountBDT")
    currency: Literal["BDT"] = "BDT"
    updated_at: str = Field(alias="updatedAt")


class CrashRoundResponse(_CatalogBase):
    id: str
    round_number: int = Field(alias="roundNumber")
    multiplier: float
    timestamp: str


class CrashBetResponse(_CatalogBase):
    id: str
    player_masked: str = Field(alias="playerMasked")
    bet_bdt: float = Field(alias="betBDT")
    cashout_multiplier: float | None = Field(default=None, alias="cashoutMultiplier")
    payout_bdt: float | None = Field(default=None, alias="payoutBDT")
    status: Literal["active", "cashed_out", "busted"]


class CrashSnapshotResponse(_CatalogBase):
    rounds: list[CrashRoundResponse]
    live_bets: list[CrashBetResponse] = Field(alias="liveBets")
    server_time: str = Field(alias="serverTime")
