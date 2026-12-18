from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Strict environment configuration for BN911 Backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "BN911 Backend API"
    app_debug: bool = False
    currency: Literal["BDT"] = "BDT"
    captcha_enabled: bool = Field(
        default=True,
        description="Require Redis-backed robot verification CAPTCHA on player registration (always enforced in production).",
    )

    # PostgreSQL (Supabase compatible asyncpg URL)
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/bn911",
        description="Async SQLAlchemy PostgreSQL connection URL.",
    )
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=100)
    db_echo: bool = False

    # Redis
    redis_url: str | None = Field(
        default=None,
        description="Redis connection URL. Mandatory in production; optional in dev for in-memory fallback.",
    )

    # JWT Authentication
    jwt_secret_key: str = Field(
        default="dev-only-insecure-secret-change-in-production-32chars",
        min_length=16,
    )
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = Field(default=30, ge=5, le=1440)
    jwt_refresh_expire_days: int = Field(default=14, ge=1, le=90)

    # CORS & Frontend
    cors_origins: str = "http://localhost:3000"
    frontend_base_url: str = "http://localhost:3000"

    # Admin Bootstrap (optional owner email/phone auto-granted is_admin=True)
    admin_bootstrap_email: str | None = Field(
        default=None,
        description="Optional owner email automatically granted is_admin=True on register/login.",
    )
    admin_bootstrap_phone: str | None = Field(
        default=None,
        description="Optional owner BD phone number automatically granted is_admin=True on register/login.",
    )

    # SoftAggregator Seamless-Wallet Integration
    softaggregator_mode: Literal["sandbox", "live"] = "sandbox"
    softaggregator_base_url: str = "https://api.softaggregator.com/api/v1"
    softaggregator_api_login: str = "bn911_sandbox_login"
    softaggregator_api_password: str = "sandbox-placeholder-password"
    softaggregator_salt_key: str = "sandbox-placeholder-salt-key"
    softaggregator_timestamp_tolerance_seconds: int = Field(default=30, ge=5, le=3600)
    softaggregator_allowed_ips: str = ""
    softaggregator_require_hmac_header: bool = False

    # Resend.com Transactional Email (OTP verification & password reset)
    resend_api_key: str | None = Field(
        default=None,
        description="Resend.com API key for sending OTP emails (https://resend.com).",
    )
    resend_from_email: str = Field(
        default="BN911 <no-reply@bn911.com>",
        description="Verified sender address configured in Resend.",
    )
    resend_api_base_url: str = Field(
        default="https://api.resend.com",
        description="Resend API base URL.",
    )

    # OTP Security Policy
    otp_ttl_seconds: int = Field(default=300, ge=60, le=1800)
    otp_resend_cooldown_seconds: int = Field(default=60, ge=5, le=300)
    otp_max_attempts: int = Field(default=5, ge=3, le=10)

    # Google Sign-In (OAuth 2.0 Web Client ID)
    google_client_id: str | None = Field(
        default=None,
        description="Google OAuth 2.0 Web Client ID used to verify Google ID tokens.",
    )
    google_tokeninfo_url: str = Field(
        default="https://oauth2.googleapis.com/tokeninfo",
        description="Google OAuth tokeninfo endpoint for ID token verification.",
    )

    @field_validator(
        "redis_url",
        "admin_bootstrap_email",
        "admin_bootstrap_phone",
        "resend_api_key",
        "google_client_id",
        mode="before",
    )
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_production_safety(self) -> "Settings":
        if self.app_env == "production":
            if not self.redis_url:
                raise ValueError(
                    "REDIS_URL must be configured when APP_ENV=production."
                )
            if "dev-only-insecure" in self.jwt_secret_key or "CHANGE_ME" in self.jwt_secret_key:
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a strong secret in production."
                )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @property
    def uses_supabase_pgbouncer(self) -> bool:
        url_lower = self.database_url.lower()
        return ":6543/" in url_lower or "pooler.supabase.com" in url_lower

    @property
    def softaggregator_allowed_ip_set(self) -> set[str]:
        return {
            ip.strip()
            for ip in self.softaggregator_allowed_ips.split(",")
            if ip.strip()
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
