from __future__ import annotations

from datetime import date, datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.core.security import normalize_bd_phone
from app.models.enums import TransactionStatus, TransactionType

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class UpdateProfileRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    display_name: str | None = None
    email: str | None = None
    withdrawer_name: str | None = None
    facebook_id: str | None = None
    google_account: str | None = None
    whatsapp_number: str | None = None
    phone: str | None = None

    @field_validator("display_name")
    @classmethod
    def _validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if len(trimmed) < 2 or len(trimmed) > 60:
            raise ValueError("Display name must be between 2 and 60 characters.")
        return trimmed

    @field_validator("withdrawer_name")
    @classmethod
    def _validate_withdrawer_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if len(trimmed) < 2 or len(trimmed) > 80:
            raise ValueError("Withdrawer name must be between 2 and 80 characters.")
        return trimmed

    @field_validator("facebook_id", "google_account", "whatsapp_number")
    @classmethod
    def _validate_optional_contact(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        if len(trimmed) > 120:
            raise ValueError("Contact field must not exceed 120 characters.")
        return trimmed

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not normalized:
            return None
        if len(normalized) > 255 or not _EMAIL_RE.match(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return None
        return normalize_bd_phone(trimmed)

    @model_validator(mode="after")
    def _require_at_least_one_field(self) -> "UpdateProfileRequest":
        if not self.model_fields_set:
            raise ValueError("At least one profile field must be provided.")
        return self


class SetWithdrawPasswordRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    new_password: str
    confirm_password: str
    current_password: str | None = None

    @field_validator("new_password")
    @classmethod
    def _validate_new_password(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 4 or len(trimmed) > 20:
            raise ValueError("Withdrawal password must be between 4 and 20 characters.")
        if len(trimmed.encode("utf-8")) > 72:
            raise ValueError("Withdrawal password must not exceed 72 UTF-8 bytes.")
        return trimmed

    @field_validator("confirm_password")
    @classmethod
    def _validate_confirm_password(cls, value: str) -> str:
        return value.strip()

    @field_validator("current_password")
    @classmethod
    def _clean_current_password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed if trimmed else None

    @model_validator(mode="after")
    def _passwords_must_match(self) -> "SetWithdrawPasswordRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("New withdrawal password and confirmation do not match.")
        return self


class SetWithdrawPasswordResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    has_withdraw_password: bool = True
    message: str


class ChangeLoginPasswordRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    current_password: str
    new_password: str = Field(min_length=6, max_length=72)
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def _check_new_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 UTF-8 bytes.")
        return value

    @model_validator(mode="after")
    def _check_match(self) -> "ChangeLoginPasswordRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("New password and confirmation do not match.")
        return self


class ChangeLoginPasswordResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    message: str


class VerificationSendRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    channel: Literal["phone", "email"]
    target: str | None = None

    @field_validator("target")
    @classmethod
    def _clean_target(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed if trimmed else None


class VerificationSendResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    channel: Literal["phone", "email"]
    target_masked: str = Field(alias="targetMasked")
    expires_in_seconds: int = Field(default=300, alias="expiresInSeconds")
    resend_cooldown_seconds: int = Field(default=60, alias="resendCooldownSeconds")
    delivered_via: Literal["resend", "internal"] = Field(default="internal", alias="deliveredVia")
    message: str
    dev_code: str | None = Field(default=None, alias="devCode")


class VerificationConfirmRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    channel: Literal["phone", "email"]
    code: str = Field(min_length=4, max_length=12)

    @field_validator("code")
    @classmethod
    def _strip_code(cls, value: str) -> str:
        return value.strip()


class BetHistoryItemResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    type: TransactionType
    game_slug: str | None = None
    amount_bdt: float = Field(alias="amountBDT")
    status: TransactionStatus
    reference: str
    provider_round_id: str | None = None
    created_at: datetime
    note: str | None = None


class BetHistoryResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    items: list[BetHistoryItemResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
    total_bets_count: int
    total_wagered_bdt: float = Field(alias="totalWageredBDT")
    total_won_bdt: float = Field(alias="totalWonBDT")


class PersonalReportDailyRow(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    date: date
    deposit_bdt: float = Field(alias="depositBDT")
    withdraw_bdt: float = Field(alias="withdrawBDT")
    valid_bet_bdt: float = Field(alias="validBetBDT")
    win_bdt: float = Field(alias="winBDT")
    bonus_bdt: float = Field(alias="bonusBDT")
    net_profit_bdt: float = Field(alias="netProfitBDT")


class PersonalReportResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    range_key: Literal["today", "yesterday", "7d", "custom"] = Field(alias="rangeKey")
    start_date: date = Field(alias="startDate")
    end_date: date = Field(alias="endDate")
    timezone_label: str = Field(default="GMT + 6", alias="timezoneLabel")
    deposit_bdt: float = Field(alias="depositBDT")
    withdraw_bdt: float = Field(alias="withdrawBDT")
    valid_bet_bdt: float = Field(alias="validBetBDT")
    win_bdt: float = Field(alias="winBDT")
    bonus_bdt: float = Field(alias="bonusBDT")
    rebate_bdt: float = Field(alias="rebateBDT")
    net_profit_bdt: float = Field(alias="netProfitBDT")
    total_transactions_count: int = Field(alias="totalTransactionsCount")
    has_data: bool = Field(alias="hasData")
    daily_rows: list[PersonalReportDailyRow] = Field(alias="dailyRows")

