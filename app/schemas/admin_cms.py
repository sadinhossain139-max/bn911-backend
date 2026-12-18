from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.models.enums import KycStatus, PaymentMethod, TransactionStatus, TransactionType, VipTierName

TWO_PLACES = Decimal("0.01")


def _quantize_decimal(value: Decimal, *, min_value: Decimal, label: str) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"{label} must be a valid number.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError(f"{label} cannot have more than 2 decimal places.")
    quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if quantized < min_value:
        raise ValueError(f"{label} must be at least ৳{min_value:,.2f}.")
    return quantized


class PaymentChannelResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    method: Literal["bkash", "nagad"]
    label: str
    account_number: str = Field(alias="accountNumber")
    account_type: Literal["personal", "agent", "merchant"] = Field(alias="accountType")
    instruction_bn: str = Field(alias="instructionBn")
    min_deposit_bdt: float = Field(alias="minDepositBDT")
    max_deposit_bdt: float = Field(alias="maxDepositBDT")
    is_active: bool = Field(alias="isActive")
    sort_order: int = Field(alias="sortOrder")
    updated_at: datetime = Field(alias="updatedAt")


class PaymentChannelCreateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    method: Literal["bkash", "nagad"]
    label: str = Field(min_length=2, max_length=80)
    account_number: str = Field(min_length=4, max_length=32, alias="accountNumber")
    account_type: Literal["personal", "agent", "merchant"] = Field(
        default="personal", alias="accountType"
    )
    instruction_bn: str = Field(min_length=4, max_length=1000, alias="instructionBn")
    min_deposit_bdt: Decimal = Field(default=Decimal("200.00"), alias="minDepositBDT")
    max_deposit_bdt: Decimal = Field(default=Decimal("100000.00"), alias="maxDepositBDT")
    is_active: bool = Field(default=True, alias="isActive")
    sort_order: int = Field(default=0, alias="sortOrder")

    @field_validator("label", "account_number", "instruction_bn")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Field cannot be empty.")
        return trimmed

    @field_validator("min_deposit_bdt")
    @classmethod
    def _check_min_deposit(cls, value: Decimal) -> Decimal:
        return _quantize_decimal(value, min_value=Decimal("100.00"), label="Minimum deposit")

    @field_validator("max_deposit_bdt")
    @classmethod
    def _check_max_deposit(cls, value: Decimal) -> Decimal:
        return _quantize_decimal(value, min_value=Decimal("100.00"), label="Maximum deposit")

    @model_validator(mode="after")
    def _check_range(self) -> "PaymentChannelCreateRequest":
        if self.max_deposit_bdt < self.min_deposit_bdt:
            raise ValueError("maxDepositBDT must be greater than or equal to minDepositBDT.")
        return self


class PaymentChannelUpdateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    method: Literal["bkash", "nagad"] | None = None
    label: str | None = Field(default=None, min_length=2, max_length=80)
    account_number: str | None = Field(default=None, min_length=4, max_length=32, alias="accountNumber")
    account_type: Literal["personal", "agent", "merchant"] | None = Field(
        default=None, alias="accountType"
    )
    instruction_bn: str | None = Field(default=None, min_length=4, max_length=1000, alias="instructionBn")
    min_deposit_bdt: Decimal | None = Field(default=None, alias="minDepositBDT")
    max_deposit_bdt: Decimal | None = Field(default=None, alias="maxDepositBDT")
    is_active: bool | None = Field(default=None, alias="isActive")
    sort_order: int | None = Field(default=None, alias="sortOrder")

    @field_validator("label", "account_number", "instruction_bn")
    @classmethod
    def _strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Field cannot be empty.")
        return trimmed

    @field_validator("min_deposit_bdt")
    @classmethod
    def _check_min_deposit(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _quantize_decimal(value, min_value=Decimal("100.00"), label="Minimum deposit")

    @field_validator("max_deposit_bdt")
    @classmethod
    def _check_max_deposit(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        return _quantize_decimal(value, min_value=Decimal("100.00"), label="Maximum deposit")


class SiteNoticeResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    title: str
    body: str
    image_url: str | None = Field(default=None, alias="imageUrl")
    badge: str | None = None
    cta_label: str | None = Field(default=None, alias="ctaLabel")
    cta_href: str | None = Field(default=None, alias="ctaHref")
    is_active: bool = Field(alias="isActive")
    sort_order: int = Field(alias="sortOrder")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class SiteNoticeCreateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    title: str = Field(min_length=2, max_length=160)
    body: str = Field(min_length=4, max_length=4000)
    image_url: str | None = Field(default=None, alias="imageUrl")
    badge: str | None = Field(default=None, max_length=48)
    cta_label: str | None = Field(default=None, max_length=64, alias="ctaLabel")
    cta_href: str | None = Field(default=None, max_length=255, alias="ctaHref")
    is_active: bool = Field(default=True, alias="isActive")
    sort_order: int = Field(default=0, alias="sortOrder")

    @field_validator("title", "body")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Field cannot be empty.")
        return trimmed


class SiteNoticeUpdateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    title: str | None = Field(default=None, min_length=2, max_length=160)
    body: str | None = Field(default=None, min_length=4, max_length=4000)
    image_url: str | None = Field(default=None, alias="imageUrl")
    badge: str | None = Field(default=None, max_length=48)
    cta_label: str | None = Field(default=None, max_length=64, alias="ctaLabel")
    cta_href: str | None = Field(default=None, max_length=255, alias="ctaHref")
    is_active: bool | None = Field(default=None, alias="isActive")
    sort_order: int | None = Field(default=None, alias="sortOrder")


class HeroBannerResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    title: str
    subtitle: str | None = None
    image_url: str = Field(alias="imageUrl")
    cta_href: str = Field(alias="ctaHref")
    is_active: bool = Field(alias="isActive")
    sort_order: int = Field(alias="sortOrder")
    updated_at: datetime = Field(alias="updatedAt")


class HeroBannerCreateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    title: str = Field(min_length=2, max_length=160)
    subtitle: str | None = Field(default=None, max_length=255)
    image_url: str = Field(min_length=2, alias="imageUrl")
    cta_href: str = Field(default="/promotions", max_length=255, alias="ctaHref")
    is_active: bool = Field(default=True, alias="isActive")
    sort_order: int = Field(default=0, alias="sortOrder")

    @field_validator("title", "image_url", "cta_href")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Field cannot be empty.")
        return trimmed


class HeroBannerUpdateRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    title: str | None = Field(default=None, min_length=2, max_length=160)
    subtitle: str | None = Field(default=None, max_length=255)
    image_url: str | None = Field(default=None, min_length=2, alias="imageUrl")
    cta_href: str | None = Field(default=None, max_length=255, alias="ctaHref")
    is_active: bool | None = Field(default=None, alias="isActive")
    sort_order: int | None = Field(default=None, alias="sortOrder")


class AdminOverviewResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    total_users: int = Field(alias="totalUsers")
    pending_deposits_count: int = Field(alias="pendingDepositsCount")
    pending_deposits_bdt: float = Field(alias="pendingDepositsBDT")
    pending_withdrawals_count: int = Field(alias="pendingWithdrawalsCount")
    pending_withdrawals_bdt: float = Field(alias="pendingWithdrawalsBDT")
    active_payment_channels_count: int = Field(alias="activePaymentChannelsCount")
    active_notices_count: int = Field(alias="activeNoticesCount")
    active_banners_count: int = Field(alias="activeBannersCount")


class AdminTransactionResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    user_id: str = Field(alias="userId")
    username: str
    user_phone: str | None = Field(default=None, alias="userPhone")
    type: TransactionType
    method: PaymentMethod | None = None
    amount_bdt: float = Field(alias="amountBDT")
    balance_before_bdt: float = Field(alias="balanceBeforeBDT")
    balance_after_bdt: float = Field(alias="balanceAfterBDT")
    status: TransactionStatus
    reference: str
    sender_account: str | None = Field(default=None, alias="senderAccount")
    external_trx_id: str | None = Field(default=None, alias="externalTrxId")
    note: str | None = None
    created_at: datetime = Field(alias="createdAt")


class AdminPaginatedTransactionsResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    items: list[AdminTransactionResponse]
    total: int
    page: int
    page_size: int = Field(alias="pageSize")
    total_pages: int = Field(alias="totalPages")


class AdminApproveTransactionRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    admin_note: str | None = Field(default=None, max_length=300, alias="adminNote")


class AdminRejectTransactionRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    reason: str = Field(min_length=3, max_length=300)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 3:
            raise ValueError("Rejection reason must be at least 3 characters.")
        return trimmed


class AdminUserResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    username: str
    display_name: str = Field(alias="displayName")
    email: str | None = None
    phone: str | None = None
    vip_tier: VipTierName = Field(alias="vipTier")
    kyc_status: KycStatus = Field(alias="kycStatus")
    is_admin: bool = Field(alias="isAdmin")
    is_active: bool = Field(alias="isActive")
    referral_code: str | None = Field(default=None, alias="referralCode")
    available_bdt: float = Field(alias="availableBDT")
    bonus_bdt: float = Field(alias="bonusBDT")
    locked_bdt: float = Field(alias="lockedBDT")
    total_wagered_bdt: float = Field(alias="totalWageredBDT")
    created_at: datetime = Field(alias="createdAt")


class AdminPaginatedUsersResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    items: list[AdminUserResponse]
    total: int
    page: int
    page_size: int = Field(alias="pageSize")
    total_pages: int = Field(alias="totalPages")


class DeleteResultResponse(BaseModel):
    deleted: bool = True
    id: str
