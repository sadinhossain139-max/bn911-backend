from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import (
    KycStatus,
    NotificationCategory,
    SupportTicketStatus,
    VipTierName,
)

if TYPE_CHECKING:
    from app.models.game import GameSession
    from app.models.rewards import UserPromotion
    from app.models.wallet import Transaction, UserEWallet, Wallet


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]  # type: ignore[attr-defined]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("total_wagered_bdt >= 0", name="ck_users_total_wagered_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    username: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    vip_tier: Mapped[VipTierName] = mapped_column(
        SAEnum(VipTierName, name="vip_tier_enum", values_callable=_enum_values),
        nullable=False,
        default=VipTierName.BRONZE,
        server_default=VipTierName.BRONZE.value,
    )
    total_wagered_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    kyc_status: Mapped[KycStatus] = mapped_column(
        SAEnum(KycStatus, name="kyc_status_enum", values_callable=_enum_values),
        nullable=False,
        default=KycStatus.UNVERIFIED,
        server_default=KycStatus.UNVERIFIED.value,
    )
    is_age_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    is_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    referral_code: Mapped[str | None] = mapped_column(
        String(16), unique=True, nullable=True, index=True
    )
    referred_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    account_number: Mapped[str | None] = mapped_column(
        String(16), unique=True, nullable=True, index=True
    )
    withdraw_password_hash: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    withdrawer_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    facebook_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    google_account: Mapped[str | None] = mapped_column(String(120), nullable=True)
    google_sub: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True, index=True)
    whatsapp_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    email_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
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

    wallet: Mapped[Wallet | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    ewallets: Mapped[list[UserEWallet]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    transactions: Mapped[list[Transaction]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    game_sessions: Mapped[list[GameSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    responsible_gaming: Mapped[ResponsibleGamingSetting | None] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    user_promotions: Mapped[list[UserPromotion]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    support_tickets: Mapped[list[SupportTicket]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class ResponsibleGamingSetting(Base):
    __tablename__ = "responsible_gaming_settings"
    __table_args__ = (
        CheckConstraint(
            "daily_deposit_limit_bdt IS NULL OR daily_deposit_limit_bdt >= 500",
            name="ck_rg_daily_deposit_min",
        ),
        CheckConstraint(
            "weekly_loss_limit_bdt IS NULL OR weekly_loss_limit_bdt >= 500",
            name="ck_rg_weekly_loss_min",
        ),
        CheckConstraint(
            "daily_wager_limit_bdt IS NULL OR daily_wager_limit_bdt >= 500",
            name="ck_rg_daily_wager_min",
        ),
        CheckConstraint(
            "session_reminder_minutes >= 15 AND session_reminder_minutes <= 240",
            name="ck_rg_session_reminder_range",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    daily_deposit_limit_bdt: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    weekly_loss_limit_bdt: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    daily_wager_limit_bdt: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    pending_limit_changes: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    session_reminder_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default="60"
    )
    cooling_off_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    self_excluded_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="responsible_gaming")


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[NotificationCategory] = mapped_column(
        SAEnum(
            NotificationCategory,
            name="notification_category_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=NotificationCategory.SYSTEM,
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="notifications")


class SupportTicket(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        Index("ix_support_tickets_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ticket_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    topic: Mapped[str] = mapped_column(String(80), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[SupportTicketStatus] = mapped_column(
        SAEnum(
            SupportTicketStatus,
            name="support_ticket_status_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=SupportTicketStatus.OPEN,
        server_default=SupportTicketStatus.OPEN.value,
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

    user: Mapped[User] = relationship(back_populates="support_tickets")
