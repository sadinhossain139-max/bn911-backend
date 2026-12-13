from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class ReferredUserItem(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    username_masked: str = Field(alias="usernameMasked")
    joined_at: datetime = Field(alias="joinedAt")
    is_active: bool = Field(alias="isActive")


class ReferralSummaryResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    referral_code: str = Field(alias="referralCode")
    referral_link: str = Field(alias="referralLink")
    total_referred_count: int = Field(alias="totalReferredCount")
    active_referred_count: int = Field(alias="activeReferredCount")
    total_bonus_earned_bdt: float = Field(alias="totalBonusEarnedBDT")
    referrals: list[ReferredUserItem]
