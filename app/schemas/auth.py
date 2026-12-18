from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.core.security import normalize_bd_phone
from app.models.enums import KycStatus, VipTierName

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,20}$")
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class CaptchaResponse(BaseModel):
    """Server-generated SVG CAPTCHA challenge payload."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    captcha_id: str
    image_data_url: str
    expires_in_seconds: int = 300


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
    email: str | None = None
    phone: str | None = None
    vip_tier: VipTierName
    vip_progress_percent: int = Field(ge=0, le=100)
    total_wagered_bdt: float = Field(alias="totalWageredBDT")
    kyc_status: KycStatus
    is_age_verified: bool
    is_admin: bool = False
    referral_code: str
    account_number: str
    has_withdraw_password: bool = False
    withdrawer_name: str | None = None
    facebook_id: str | None = None
    google_account: str | None = None
    whatsapp_number: str | None = None
    phone_verified: bool = False
    email_verified: bool = False
    bound_ewallets_count: int = 0
    security_score: int = 0
    security_level: Literal["Low", "Medium", "High"] = "Low"
    joined_at: datetime


class RegisterRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    phone: str
    password: str = Field(min_length=6, max_length=72)
    confirm_password: str | None = None
    is_adult_confirmed: bool = True
    is_age_verified: bool | None = None
    accepted_terms: bool = True
    captcha_id: str | None = None
    captcha_answer: str | None = None

    username: str | None = None
    display_name: str | None = None
    email: str | None = None
    referral_code: str | None = None

    @field_validator("username", "email", "display_name", mode="before")
    @classmethod
    def _empty_optional_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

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
    def _validate_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not _USERNAME_RE.match(trimmed):
            raise ValueError(
                "Username must be 3-20 characters using letters, numbers, or underscores."
            )
        return trimmed

    @field_validator("display_name")
    @classmethod
    def _validate_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if len(trimmed) > 120:
            raise ValueError("Display name must not exceed 120 characters.")
        return trimmed

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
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

    @model_validator(mode="after")
    def _validate_confirmations(self) -> "RegisterRequest":
        if self.confirm_password is not None and self.confirm_password != self.password:
            raise ValueError("Passwords do not match.")
        if self.is_adult_confirmed is not True or self.is_age_verified is False:
            raise ValueError("You must confirm you are at least 18 years old.")
        if self.accepted_terms is not True:
            raise ValueError(
                "You must accept the Terms of Service and Responsible Gaming policy."
            )
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    identifier: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=72)
    remember_me: bool = False

    @model_validator(mode="before")
    @classmethod
    def _normalize_identifier_source(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        raw_identifier = data.get("identifier")
        raw_phone = data.get("phone")
        if (
            raw_identifier is None
            or (isinstance(raw_identifier, str) and not raw_identifier.strip())
        ) and isinstance(raw_phone, str) and raw_phone.strip():
            updated = dict(data)
            updated["identifier"] = raw_phone.strip()
            return updated
        return data

    @field_validator("identifier")
    @classmethod
    def _strip_identifier(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Identifier cannot be blank.")
        return trimmed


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


class ForgotPasswordSendRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    identifier: str = Field(min_length=3, max_length=255)

    @field_validator("identifier")
    @classmethod
    def _clean_identifier(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Please enter your email, phone, username, or account number.")
        return trimmed


class ForgotPasswordSendResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    email_masked: str = Field(alias="emailMasked")
    expires_in_seconds: int = Field(default=300, alias="expiresInSeconds")
    resend_cooldown_seconds: int = Field(default=60, alias="resendCooldownSeconds")
    delivered_via: Literal["resend", "internal"] = Field(default="resend", alias="deliveredVia")
    message: str
    dev_code: str | None = Field(default=None, alias="devCode")


class ForgotPasswordVerifyRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    identifier: str = Field(min_length=3, max_length=255)
    code: str = Field(min_length=4, max_length=12)

    @field_validator("identifier", "code")
    @classmethod
    def _strip_fields(cls, value: str) -> str:
        return value.strip()


class ForgotPasswordVerifyResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    reset_token: str = Field(alias="resetToken")
    expires_in_seconds: int = Field(default=600, alias="expiresInSeconds")
    message: str


class ForgotPasswordResetRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    reset_token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=6, max_length=72)
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def _check_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must not exceed 72 UTF-8 bytes.")
        return value

    @model_validator(mode="after")
    def _check_passwords_match(self) -> "ForgotPasswordResetRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("New password and confirmation do not match.")
        return self


class ForgotPasswordResetResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    message: str


class GoogleAuthRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id_token: str = Field(min_length=20, max_length=4096)
    referral_code: str | None = None
    is_adult_confirmed: bool = True

    @field_validator("referral_code", mode="before")
    @classmethod
    def _clean_ref(cls, value: object) -> str | None:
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

