from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.core.security import normalize_bd_phone
from app.models.enums import KycStatus, VipTierName

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,20}$")
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class UserProfileResponse(BaseModel):
    """CamelCase user profile payload aligned 1:1 with frontend UserProfile."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )

    id: str
    username: str
    display_name: str
    email: str
    phone: str
    vip_tier: VipTierName
    vip_progress_percent: int = Field(ge=0, le=100)
    total_wagered_bdt: float = Field(alias="totalWageredBDT")
    kyc_status: KycStatus
    is_age_verified: bool
    is_admin: bool = False
    referral_code: str
    account_number: str
    has_withdraw_password: bool = False
    joined_at: datetime


class RegisterRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    username: str
    display_name: str | None = None
    email: str
    phone: str
    password: str = Field(min_length=6, max_length=72)
    is_age_verified: bool
    accepted_terms: bool
    referral_code: str | None = None

    @field_validator("referral_code", mode="before")
    @classmethod
    def _clean_referral_code(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Referral code must be a string.")
        cleaned = value.strip().upper()
        if not cleaned:
            return None
        if len(cleaned) > 16:
            raise ValueError("Referral code must not exceed 16 characters.")
        return cleaned

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        trimmed = value.strip()
        if not _USERNAME_RE.match(trimmed):
            raise ValueError(
                "Username must be 3-20 characters using letters, numbers, or underscores."
            )
        return trimmed

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _EMAIL_RE.match(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, value: str) -> str:
        return normalize_bd_phone(value)

    @field_validator("password")
    @classmethod
    def _validate_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 UTF-8 bytes.")
        return value

    @field_validator("is_age_verified")
    @classmethod
    def _require_18_plus(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("You must confirm you are at least 18 years old.")
        return value

    @field_validator("accepted_terms")
    @classmethod
    def _require_terms(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError(
                "You must accept the Terms of Service and Responsible Gaming policy."
            )
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    identifier: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=72)
    remember_me: bool = False


class RefreshRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    refresh_token: str | None = None


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserProfileResponse
