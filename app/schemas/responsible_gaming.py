from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

TWO_PLACES = Decimal("0.01")
ALLOWED_REMINDER_MINUTES = frozenset({30, 60, 90, 120})

LimitFieldLiteral = Literal[
    "dailyDepositLimitBDT",
    "weeklyLossLimitBDT",
    "dailyWagerLimitBDT",
]


def _validate_optional_limit(
    value: Decimal | None,
    *,
    min_value: Decimal,
    max_value: Decimal,
    label: str,
) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite():
        raise ValueError(f"{label} must be a valid number.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError(f"{label} cannot have more than 2 decimal places.")
    quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if quantized < min_value:
        raise ValueError(f"{label} must be at least ৳{min_value:,.2f} or disabled.")
    if quantized > max_value:
        raise ValueError(f"{label} cannot exceed ৳{max_value:,.2f}.")
    return quantized


class PendingLimitChangeResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    field: LimitFieldLiteral
    requested_value_bdt: float | None = Field(default=None, alias="requestedValueBDT")
    effective_at: str = Field(alias="effectiveAt")


class ResponsibleGamingSettingsResponse(BaseModel):
    """Superset of frontend ResponsibleGamingSettings with 24h pending limit visibility."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    daily_deposit_limit_bdt: float | None = Field(
        default=None, alias="dailyDepositLimitBDT"
    )
    weekly_loss_limit_bdt: float | None = Field(
        default=None, alias="weeklyLossLimitBDT"
    )
    daily_wager_limit_bdt: float | None = Field(
        default=None, alias="dailyWagerLimitBDT"
    )
    session_reminder_minutes: int = Field(alias="sessionReminderMinutes")
    cooling_off_until: str | None = Field(default=None, alias="coolingOffUntil")
    self_excluded_until: str | None = Field(default=None, alias="selfExcludedUntil")
    pending_limit_changes: list[PendingLimitChangeResponse] = Field(
        default_factory=list, alias="pendingLimitChanges"
    )
    is_restricted: bool = Field(alias="isRestricted")


class ResponsibleGamingUsageResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    today_deposited_bdt: float = Field(alias="todayDepositedBDT")
    today_wagered_bdt: float = Field(alias="todayWageredBDT")
    weekly_net_loss_bdt: float = Field(alias="weeklyNetLossBDT")
    remaining_daily_deposit_bdt: float | None = Field(
        default=None, alias="remainingDailyDepositBDT"
    )
    remaining_daily_wager_bdt: float | None = Field(
        default=None, alias="remainingDailyWagerBDT"
    )
    remaining_weekly_loss_bdt: float | None = Field(
        default=None, alias="remainingWeeklyLossBDT"
    )


class UpdateLimitsRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    daily_deposit_limit_bdt: Decimal | None = Field(
        default=None, alias="dailyDepositLimitBDT"
    )
    weekly_loss_limit_bdt: Decimal | None = Field(
        default=None, alias="weeklyLossLimitBDT"
    )
    daily_wager_limit_bdt: Decimal | None = Field(
        default=None, alias="dailyWagerLimitBDT"
    )
    session_reminder_minutes: int | None = Field(
        default=None, alias="sessionReminderMinutes"
    )

    @field_validator("daily_deposit_limit_bdt")
    @classmethod
    def _validate_daily_deposit(cls, value: Decimal | None) -> Decimal | None:
        return _validate_optional_limit(
            value,
            min_value=Decimal("500.00"),
            max_value=Decimal("5000000.00"),
            label="Daily deposit limit",
        )

    @field_validator("weekly_loss_limit_bdt")
    @classmethod
    def _validate_weekly_loss(cls, value: Decimal | None) -> Decimal | None:
        return _validate_optional_limit(
            value,
            min_value=Decimal("500.00"),
            max_value=Decimal("5000000.00"),
            label="Weekly loss limit",
        )

    @field_validator("daily_wager_limit_bdt")
    @classmethod
    def _validate_daily_wager(cls, value: Decimal | None) -> Decimal | None:
        return _validate_optional_limit(
            value,
            min_value=Decimal("500.00"),
            max_value=Decimal("10000000.00"),
            label="Daily wager limit",
        )

    @field_validator("session_reminder_minutes")
    @classmethod
    def _validate_reminder(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value not in ALLOWED_REMINDER_MINUTES:
            raise ValueError(
                "Session reminder interval must be one of 30, 60, 90, or 120 minutes."
            )
        return value


class CoolingOffRequest(BaseModel):
    duration: Literal["24h", "7d", "30d"]


class SelfExclusionRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    duration: Literal["6m", "1y", "5y"]
    confirmed_consequences: bool = Field(alias="confirmedConsequences")

    @field_validator("confirmed_consequences")
    @classmethod
    def _require_confirmation(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError(
                "You must explicitly confirm the consequences before activating self-exclusion."
            )
        return value
