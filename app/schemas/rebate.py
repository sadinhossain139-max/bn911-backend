from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.models.enums import VipTierName
from app.schemas.wallet import WalletBalanceResponse


class RebateHistoryItem(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    rebate_date: date = Field(alias="rebateDate")
    slot_bdt: float = Field(alias="slotBDT")
    live_bdt: float = Field(alias="liveBDT")
    sports_bdt: float = Field(alias="sportsBDT")
    poker_bdt: float = Field(alias="pokerBDT")
    fish_bdt: float = Field(alias="fishBDT")
    total_bdt: float = Field(alias="totalBDT")
    created_at: datetime = Field(alias="createdAt")


class RebateSummaryResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    date: date
    timezone_label: str = Field(default="GMT + 6", alias="timezoneLabel")
    vip_tier: VipTierName = Field(alias="vipTier")
    rebate_rate_percent: float = Field(alias="rebateRatePercent")
    slot_bdt: float = Field(alias="slotBDT")
    live_bdt: float = Field(alias="liveBDT")
    sports_bdt: float = Field(alias="sportsBDT")
    poker_bdt: float = Field(alias="pokerBDT")
    fish_bdt: float = Field(alias="fishBDT")
    total_bdt: float = Field(alias="totalBDT")
    can_claim: bool = Field(alias="canClaim")
    history: list[RebateHistoryItem]


class RebateClaimResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    claimed_bdt: float = Field(alias="claimedBDT")
    message: str
    balance: WalletBalanceResponse
    summary: RebateSummaryResponse
