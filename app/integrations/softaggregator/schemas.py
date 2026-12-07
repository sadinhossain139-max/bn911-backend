from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

TWO_PLACES = Decimal("0.01")


def _validate_amount(value: Decimal, *, allow_zero: bool) -> Decimal:
    if not value.is_finite():
        raise ValueError("Amount must be a finite decimal.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("Amount cannot have more than 2 decimal places.")
    quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if allow_zero:
        if quantized < Decimal("0.00"):
            raise ValueError("Amount cannot be negative.")
    else:
        if quantized <= Decimal("0.00"):
            raise ValueError("Amount must be greater than 0.00 BDT.")
    return quantized


class _SoftAggregatorBase(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )


class SoftAggregatorBalanceRequest(_SoftAggregatorBase):
    session_token: str | None = None
    player_id: str = Field(min_length=1)
    currency: Literal["BDT"]


class SoftAggregatorDebitRequest(_SoftAggregatorBase):
    transaction_id: str = Field(min_length=1, max_length=100)
    round_id: str = Field(min_length=1, max_length=100)
    session_token: str = Field(min_length=1, max_length=128)
    player_id: str = Field(min_length=1)
    game_id: str = Field(min_length=1, max_length=120)
    amount: Decimal
    currency: Literal["BDT"]

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_amount(value, allow_zero=False)


class SoftAggregatorCreditRequest(_SoftAggregatorBase):
    transaction_id: str = Field(min_length=1, max_length=100)
    round_id: str = Field(min_length=1, max_length=100)
    session_token: str | None = None
    player_id: str = Field(min_length=1)
    game_id: str = Field(min_length=1, max_length=120)
    amount: Decimal
    currency: Literal["BDT"]
    is_round_finished: bool = True

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_amount(value, allow_zero=True)


class SoftAggregatorRollbackRequest(_SoftAggregatorBase):
    transaction_id: str = Field(min_length=1, max_length=100)
    original_transaction_id: str = Field(min_length=1, max_length=100)
    round_id: str | None = None
    player_id: str = Field(min_length=1)
    game_id: str | None = None
    currency: Literal["BDT"]


class SoftAggregatorCallbackResponse(BaseModel):
    status: Literal["OK", "ERROR"]
    error_code: str | None = None
    message: str | None = None
    currency: Literal["BDT"] = "BDT"
    balance: float | None = None
    operator_transaction_id: str | None = None
    idempotent_replay: bool = False
