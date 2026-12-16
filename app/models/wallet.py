from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import PaymentMethod, TransactionStatus, TransactionType

if TYPE_CHECKING:
    from app.models.user import User


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]  # type: ignore[attr-defined]


class Wallet(Base):
    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint("currency = 'BDT'", name="ck_wallets_currency_bdt_only"),
        CheckConstraint("available_bdt >= 0", name="ck_wallets_available_non_negative"),
        CheckConstraint("bonus_bdt >= 0", name="ck_wallets_bonus_non_negative"),
        CheckConstraint("locked_bdt >= 0", name="ck_wallets_locked_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="BDT", server_default="BDT"
    )
    available_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    bonus_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    locked_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="wallet")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount_bdt >= 0", name="ck_transactions_amount_non_negative"),
        Index("ix_transactions_user_created_desc", "user_id", desc("created_at")),
        Index("ix_transactions_user_type_status", "user_id", "type", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[TransactionType] = mapped_column(
        SAEnum(TransactionType, name="transaction_type_enum", values_callable=_enum_values),
        nullable=False,
    )
    method: Mapped[PaymentMethod | None] = mapped_column(
        SAEnum(PaymentMethod, name="payment_method_enum", values_callable=_enum_values),
        nullable=True,
    )
    amount_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_before_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_after_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[TransactionStatus] = mapped_column(
        SAEnum(
            TransactionStatus,
            name="transaction_status_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=TransactionStatus.COMPLETED,
        server_default=TransactionStatus.COMPLETED.value,
    )
    reference: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), unique=True, nullable=True
    )
    provider_round_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    game_slug: Mapped[str | None] = mapped_column(String(80), nullable=True)
    sender_account: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_trx_id: Mapped[str | None] = mapped_column(
        String(120), nullable=True, index=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="transactions")


class UserEWallet(Base):
    __tablename__ = "user_ewallets"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "method",
            "account_number",
            name="uq_user_ewallets_user_method_number",
        ),
        Index("ix_user_ewallets_user_method", "user_id", "method"),
        CheckConstraint("method IN ('bkash', 'nagad')", name="ck_user_ewallets_method"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="ewallets")
