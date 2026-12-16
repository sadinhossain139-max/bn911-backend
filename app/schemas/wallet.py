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
    promotion_id: str | None = Field(default=None, alias="promotionId")

    @field_validator("amount_bdt")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_bdt_decimal(
            value,
            min_value=Decimal("100.00"),
            max_value=Decimal("100000.00"),
            label="Deposit amount",
        )

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: PaymentMethod | None) -> PaymentMethod | None:
        if value is not None and value not in ALLOWED_PLAYER_PAYMENT_METHODS:
            raise ValueError("Only bKash and Nagad are supported.")
        return value

    @field_validator("promotion_id", mode="before")
    @classmethod
    def _clean_promotion_id(cls, value: object) -> str | None:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return None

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
    account_ref: str | None = Field(default=None, alias="accountRef")
    ewallet_id: uuid.UUID | None = Field(default=None, alias="ewalletId")
    withdraw_password: str | None = Field(default=None, alias="withdrawPassword")

    @field_validator("amount_bdt")
    @classmethod
    def _check_amount(cls, value: Decimal) -> Decimal:
        return _validate_bdt_decimal(
            value,
            min_value=Decimal("100.00"),
            max_value=Decimal("500000.00"),
            label="Withdrawal amount",
        )

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: PaymentMethod) -> PaymentMethod:
        if value not in ALLOWED_PLAYER_PAYMENT_METHODS:
            raise ValueError("Only bKash and Nagad are supported.")
        return value

    @field_validator("account_ref", mode="before")
    @classmethod
    def _clean_account_ref(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        raise ValueError("Invalid account reference.")

    @model_validator(mode="after")
    def _check_destination(self) -> "WithdrawRequest":
        if self.account_ref is not None and (
            len(self.account_ref) < 4 or len(self.account_ref) > 80
        ):
            raise ValueError("Account reference must be between 4 and 80 characters.")
        if self.ewallet_id is None and not self.account_ref:
            raise ValueError("Select a linked e-wallet or enter a bKash/Nagad number.")
        return self


class WalletMutationResponse(BaseModel):
    transaction: TransactionResponse
    balance: WalletBalanceResponse


class UserEWalletResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    method: Literal["bkash", "nagad"]
    account_number: str = Field(alias="accountNumber")
    account_name: str = Field(alias="accountName")
    is_default: bool = Field(alias="isDefault")
    created_at: datetime = Field(alias="createdAt")


class CreateEWalletRequest(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    method: Literal["bkash", "nagad"]
    account_number: str = Field(alias="accountNumber")
    account_name: str = Field(alias="accountName", min_length=2, max_length=80)

    @field_validator("account_number")
    @classmethod
    def _validate_mfs_number(cls, value: str) -> str:
        from app.core.security import normalize_bd_phone

        normalized = normalize_bd_phone(value)
        return f"0{normalized[4:]}"

    @field_validator("account_name")
    @classmethod
    def _strip_account_name(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 2 or len(trimmed) > 80:
            raise ValueError("Account holder name must be between 2 and 80 characters.")
        return trimmed


class EWalletListResponse(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
    )

    max_per_method: int = Field(default=5, alias="maxPerMethod")
    daily_withdraw_limit_count: int = Field(default=99, alias="dailyWithdrawLimitCount")
    used_withdraw_count_today: int = Field(alias="usedWithdrawCountToday")
    remaining_withdraw_count_today: int = Field(alias="remainingWithdrawCountToday")
    min_withdraw_bdt: float = Field(default=100.0, alias="minWithdrawBDT")
    max_withdraw_bdt: float = Field(default=20000.0, alias="maxWithdrawBDT")
    items: list[UserEWalletResponse]

