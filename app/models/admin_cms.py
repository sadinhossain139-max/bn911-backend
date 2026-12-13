from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PaymentChannel(Base):
    """Admin-managed BDT deposit receiving channel (strictly bKash or Nagad)."""

    __tablename__ = "payment_channels"
    __table_args__ = (
        CheckConstraint(
            "method IN ('bkash', 'nagad')",
            name="ck_payment_channels_method_allowed",
        ),
        CheckConstraint(
            "account_type IN ('personal', 'agent', 'merchant')",
            name="ck_payment_channels_account_type",
        ),
        CheckConstraint(
            "min_deposit_bdt >= 100",
            name="ck_payment_channels_min_deposit",
        ),
        CheckConstraint(
            "max_deposit_bdt >= min_deposit_bdt",
            name="ck_payment_channels_max_ge_min",
        ),
        Index("ix_payment_channels_active_sort", "is_active", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False)
    instruction_bn: Mapped[str] = mapped_column(Text, nullable=False)
    min_deposit_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        nullable=False,
        default=Decimal("200.00"),
        server_default="200.00",
    )
    max_deposit_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        nullable=False,
        default=Decimal("100000.00"),
        server_default="100000.00",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class SiteNotice(Base):
    """Startup Notice Board popup CMS items managed by Admin."""

    __tablename__ = "site_notices"
    __table_args__ = (
        Index(
            "ix_site_notices_active_sort",
            "is_active",
            "sort_order",
            desc("created_at"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    badge: Mapped[str | None] = mapped_column(String(48), nullable=True)
    cta_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cta_href: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class HeroBanner(Base):
    """Homepage swipeable image slider banner managed by Admin."""

    __tablename__ = "hero_banners"
    __table_args__ = (
        Index("ix_hero_banners_active_sort", "is_active", "sort_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_url: Mapped[str] = mapped_column(Text, nullable=False)
    cta_href: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="/promotions",
        server_default="/promotions",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
