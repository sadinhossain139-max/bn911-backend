from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

TWO_PLACES = Decimal("0.01")


class LaunchSessionRequest(BaseModel):
    device: Literal["desktop", "mobile"] = "desktop"


class GameSessionResponse(BaseModel):
    """CamelCase game launch session response aligned 1:1 with frontend GameSession."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    session_id: str = Field(alias="sessionId")
    game_slug: str = Field(alias="gameSlug")
    launch_url: str = Field(alias="launchUrl")
    expires_at: datetime = Field(alias="expiresAt")
    server_balance_bdt: float = Field(alias="serverBalanceBDT")


class SandboxBetRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    game_slug: str = Field(min_length=1, max_length=80, alias="gameSlug")
    amount_bdt: Decimal = Field(alias="amountBDT")

    @field_validator("amount_bdt")
    @classmethod
    def _validate_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Bet amount must be a valid number.")
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("Bet amount cannot have more than 2 decimal places.")
        quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if quantized <= Decimal("0.00"):
            raise ValueError("Bet amount must be greater than 0.00 BDT.")
        return quantized
