from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.models.enums import PaymentMethod, TransactionStatus, TransactionType

TWO_PLACES = Decimal("0.01")
ALLOWED_PLAYER_PAYMENT_METHODS: tuple[PaymentMethod, ...] = (
    PaymentMethod.BKASH,
    PaymentMethod.NAGAD,
)


def _validate_bdt_decimal(
    value: Decimal,
    *,
    min_value: Decimal,
    max_value: Decimal,
    label: str,
) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"{label} must be a valid number.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError(f"{label} cannot have more than 2 decimal places.")
    quantized = value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    if quantized < min_value:
        raise ValueError(f"Minimum {label.lower()} is ৳{min_value:,.2f}.")
    if quantized > max_value:
        raise ValueError(f"Maximum {label.lower()} is ৳{max_value:,.2f}.")
    return quantized


class WalletBalanceResponse(BaseModel):
    """CamelCase BDT balance payload aligned 1:1 with frontend WalletBalance."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    available_bdt: float = Field(alias="availableBDT")
    bonus_bdt: float = Field(alias="bonusBDT")
    locked_bdt: float = Field(alias="lockedBDT")
    currency: Literal["BDT"] = "BDT"
    last_synced_at: datetime = Field(alias="lastSyncedAt")


class TransactionResponse(BaseModel):
    """CamelCase transaction payload aligned 1:1 with frontend Transaction."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    type: TransactionType
    method: PaymentMethod | None = None
    amount_bdt: float = Field(alias="amountBDT")
    status: TransactionStatus
    reference: str
    sender_account: str | None = Field(default=None, alias="senderAccount")
    external_trx_id: str | None = Field(default=None, alias="externalTrxId")
    created_at: datetime = Field(alias="createdAt")
    note: str | None = None


class PaginatedTransactionsResponse(BaseModel):
    """CamelCase paginated ledger response aligned with PaginatedResponse<Transaction>."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    items: list[TransactionResponse]
    total: int
    page: int
    page_size: int = Field(alias="pageSize")
    total_pages: int = Field(alias="totalPages")


class DepositRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    amount_bdt: Decimal = Field(alias="amountBDT")
    method: PaymentMethod | None = None
    channel_id: uuid.UUID | None = Field(default=None, alias="channelId")
    account_ref: str | None = Field(default=None, alias="accountRef")
    sender_account: str | None = Field(default=None, alias="senderAccount")
    trx_id: str | None = Field(default=None, alias="trxId")

    @field_validator("amount_bdt")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_bdt_decimal(
            value,
            min_value=Decimal("200.00"),
            max_value=Decimal("100000.00"),
            label="Deposit amount",
        )

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: PaymentMethod | None) -> PaymentMethod | None:
        if value is not None and value not in ALLOWED_PLAYER_PAYMENT_METHODS:
            raise ValueError("Only bKash and Nagad are supported.")
        return value

    @model_validator(mode="after")
    def _validate_sender_and_channel(self) -> "DepositRequest":
        if self.method is None and self.channel_id is None:
            raise ValueError("Either channelId or method (bkash/nagad) must be provided.")

        resolved = (self.sender_account or self.account_ref or "").strip()
        if len(resolved) < 4 or len(resolved) > 64:
            raise ValueError(
                "Sender account number must be between 4 and 64 characters."
            )
        self.sender_account = resolved
        self.account_ref = resolved

        if self.trx_id is not None:
            cleaned_trx = self.trx_id.strip()
            if len(cleaned_trx) < 4 or len(cleaned_trx) > 64:
                raise ValueError(
                    "Transaction ID (TrxID) must be between 4 and 64 characters."
                )
            self.trx_id = cleaned_trx

        return self


class WithdrawRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    amount_bdt: Decimal = Field(alias="amountBDT")
    method: PaymentMethod
    account_ref: str = Field(alias="accountRef")
    withdraw_password: str | None = Field(default=None, alias="withdrawPassword")

    @field_validator("amount_bdt")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_bdt_decimal(
            value,
            min_value=Decimal("500.00"),
            max_value=Decimal("500000.00"),
            label="Withdrawal amount",
        )

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: PaymentMethod) -> PaymentMethod:
        if value not in ALLOWED_PLAYER_PAYMENT_METHODS:
            raise ValueError("Only bKash and Nagad are supported.")
        return value

    @field_validator("account_ref")
    @classmethod
    def _check_account_ref(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 4 or len(trimmed) > 80:
            raise ValueError("Account reference must be between 4 and 80 characters.")
        return trimmed


class WalletMutationResponse(BaseModel):
    transaction: TransactionResponse
    balance: WalletBalanceResponse
