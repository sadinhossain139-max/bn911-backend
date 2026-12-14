from __future__ import annotations

from datetime import datetime
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.models.enums import TransactionStatus, TransactionType

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class UpdateProfileRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    display_name: str | None = None
    email: str | None = None

    @field_validator("display_name")
    @classmethod
    def _validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if len(trimmed) < 2 or len(trimmed) > 60:
            raise ValueError("Display name must be between 2 and 60 characters.")
        return trimmed

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if len(normalized) > 255 or not _EMAIL_RE.match(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @model_validator(mode="after")
    def _require_at_least_one_field(self) -> "UpdateProfileRequest":
        if self.display_name is None and self.email is None:
            raise ValueError("At least one of displayName or email must be provided.")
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
