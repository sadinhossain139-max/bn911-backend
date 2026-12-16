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
    total_deposit_bdt: float = Field(default=0.0, alias="totalDepositBDT")
    total_bet_bdt: float = Field(default=0.0, alias="totalBetBDT")
    is_valid_referral: bool = Field(default=False, alias="isValidReferral")


class AgencyTierRule(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    vip_level: str = Field(alias="vipLevel")
    bonus_label: str = Field(alias="bonusLabel")
    bonus_bdt: float = Field(alias="bonusBDT")
    min_deposit_bdt: float = Field(alias="minDepositBDT")
    min_bet_bdt: float = Field(alias="minBetBDT")
    requirements_label: str = Field(alias="requirementsLabel")


class ReferralPayoutRecord(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    amount_bdt: float = Field(alias="amountBDT")
    reference: str
    note: str | None = None
    created_at: datetime = Field(alias="createdAt")


class ReferralLeaderboardEntry(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    rank: int
    player_masked: str = Field(alias="playerMasked")
    total_rewards_bdt: float = Field(alias="totalRewardsBDT")


class ReferralRecentRewardEntry(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    phone_masked: str = Field(alias="phoneMasked")
    reward_label: str = Field(alias="rewardLabel")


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
    today_income_bdt: float = Field(default=0.0, alias="todayIncomeBDT")
    yesterday_income_bdt: float = Field(default=0.0, alias="yesterdayIncomeBDT")
    estimated_revenue_bdt: float = Field(default=1000.0, alias="estimatedRevenueBDT")
    invitation_rewards_total_bdt: float = Field(default=0.0, alias="invitationRewardsTotalBDT")
    achievement_rewards_total_bdt: float = Field(default=0.0, alias="achievementRewardsTotalBDT")
    deposit_rebate_total_bdt: float = Field(default=0.0, alias="depositRebateTotalBDT")
    agency_tiers: list[AgencyTierRule] = Field(default_factory=list, alias="agencyTiers")
    payout_records: list[ReferralPayoutRecord] = Field(default_factory=list, alias="payoutRecords")
    leaderboard: list[ReferralLeaderboardEntry] = Field(default_factory=list)
    recent_rewards: list[ReferralRecentRewardEntry] = Field(default_factory=list, alias="recentRewards")
    referrals: list[ReferredUserItem]
