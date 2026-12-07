from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.models.enums import KycStatus, NotificationCategory, PromotionCategory, VipTierName


class _EngagementBase(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


# ---------------------------------------------------------------------------
# Promotions
# ---------------------------------------------------------------------------


class PromotionResponse(_EngagementBase):
    """CamelCase promotion payload aligned 1:1 with frontend Promotion."""

    id: str
    slug: str
    title: str
    category: PromotionCategory
    badge: str | None = None
    headline_amount: str = Field(alias="headlineAmount")
    summary: str
    wagering_requirement: str = Field(alias="wageringRequirement")
    min_deposit_bdt: float = Field(alias="minDepositBDT")
    expires_at: str = Field(alias="expiresAt")
    terms: list[str]


class UserPromotionResponse(_EngagementBase):
    id: str
    promotion_slug: str = Field(alias="promotionSlug")
    promotion_title: str = Field(alias="promotionTitle")
    status: Literal["active", "completed", "expired"]
    wagering_progress_bdt: float = Field(alias="wageringProgressBDT")
    claimed_at: str = Field(alias="claimedAt")


# ---------------------------------------------------------------------------
# VIP
# ---------------------------------------------------------------------------


class VipTierResponse(_EngagementBase):
    """CamelCase VIP tier payload aligned 1:1 with frontend VipTier."""

    name: VipTierName
    min_wager_bdt: float = Field(alias="minWagerBDT")
    cashback_percent: float = Field(alias="cashbackPercent")
    weekly_bonus_bdt: float = Field(alias="weeklyBonusBDT")
    daily_withdraw_limit_bdt: float = Field(alias="dailyWithdrawLimitBDT")
    dedicated_host: bool = Field(alias="dedicatedHost")
    birthday_gift_bdt: float = Field(alias="birthdayGiftBDT")
    perks: list[str]


class VipStatusResponse(_EngagementBase):
    current_tier: VipTierName = Field(alias="currentTier")
    total_wagered_bdt: float = Field(alias="totalWageredBDT")
    vip_progress_percent: int = Field(ge=0, le=100, alias="vipProgressPercent")
    next_tier: VipTierName | None = Field(default=None, alias="nextTier")
    remaining_wager_bdt: float = Field(alias="remainingWagerBDT")
    tiers: list[VipTierResponse]


# ---------------------------------------------------------------------------
# KYC
# ---------------------------------------------------------------------------


class KycSubmitRequest(_EngagementBase):
    document_type: Literal["nid", "passport", "driving_license"] = Field(
        alias="documentType"
    )
    full_name: str = Field(min_length=2, max_length=100, alias="fullName")
    document_number: str = Field(min_length=4, max_length=40, alias="documentNumber")

    @field_validator("full_name", "document_number")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Field cannot be blank.")
        return trimmed


class KycStatusResponse(_EngagementBase):
    kyc_status: KycStatus = Field(alias="kycStatus")
    message: str


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


class NotificationResponse(_EngagementBase):
    """CamelCase notification payload aligned 1:1 with frontend NotificationItem."""

    id: str
    title: str
    message: str
    created_at: str = Field(alias="createdAt")
    read: bool
    category: NotificationCategory


class MarkAllReadResponse(_EngagementBase):
    updated_count: int = Field(alias="updatedCount")


# ---------------------------------------------------------------------------
# Support Tickets
# ---------------------------------------------------------------------------

SupportTopicLiteral = Literal[
    "wallet",
    "kyc",
    "technical",
    "responsible_gaming",
    "other",
]


class CreateSupportTicketRequest(_EngagementBase):
    topic: SupportTopicLiteral
    subject: str | None = Field(default=None, min_length=3, max_length=120)
    message: str = Field(min_length=10, max_length=2000)

    @field_validator("message")
    @classmethod
    def _strip_message(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 10:
            raise ValueError("Message must be at least 10 characters.")
        return trimmed


class SupportTicketResponse(_EngagementBase):
    id: str
    reference: str
    topic: str
    subject: str
    message: str
    status: str
    created_at: str = Field(alias="createdAt")
