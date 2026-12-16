from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import PromotionCategory, UserPromotionStatus, VipTierName

if TYPE_CHECKING:
    from app.models.user import User


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]  # type: ignore[attr-defined]


class Promotion(Base):
    __tablename__ = "promotions"
    __table_args__ = (
        CheckConstraint("min_deposit_bdt >= 0", name="ck_promotions_min_deposit_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[PromotionCategory] = mapped_column(
        SAEnum(
            PromotionCategory,
            name="promotion_category_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    badge: Mapped[str | None] = mapped_column(String(32), nullable=True)
    headline_amount: Mapped[str] = mapped_column(String(80), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    wagering_requirement: Mapped[str] = mapped_column(String(32), nullable=False)
    min_deposit_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    terms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user_promotions: Mapped[list[UserPromotion]] = relationship(
        back_populates="promotion", cascade="all, delete-orphan"
    )


class UserPromotion(Base):
    __tablename__ = "user_promotions"
    __table_args__ = (
        UniqueConstraint("user_id", "promotion_id", name="uq_user_promotions_user_promo"),
        CheckConstraint("bonus_awarded_bdt >= 0", name="ck_user_promos_bonus_non_negative"),
        CheckConstraint("wagered_bdt >= 0", name="ck_user_promos_wagered_non_negative"),
        CheckConstraint("wagering_target_bdt >= 0", name="ck_user_promos_target_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    promotion_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("promotions.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[UserPromotionStatus] = mapped_column(
        SAEnum(
            UserPromotionStatus,
            name="user_promotion_status_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=UserPromotionStatus.OPTED_IN,
        server_default=UserPromotionStatus.OPTED_IN.value,
    )
    bonus_awarded_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    wagered_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    wagering_target_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    opted_in_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped[User] = relationship(back_populates="user_promotions")
    promotion: Mapped[Promotion] = relationship(back_populates="user_promotions")


class VipTierConfig(Base):
    __tablename__ = "vip_tiers"
    __table_args__ = (
        CheckConstraint("min_wager_bdt >= 0", name="ck_vip_tiers_min_wager_non_negative"),
        CheckConstraint(
            "cashback_percent >= 0 AND cashback_percent <= 100",
            name="ck_vip_tiers_cashback_range",
        ),
    )

    name: Mapped[VipTierName] = mapped_column(
        SAEnum(VipTierName, name="vip_tier_enum", values_callable=_enum_values),
        primary_key=True,
    )
    rank_order: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    min_wager_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    cashback_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    weekly_bonus_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    daily_withdraw_limit_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False
    )
    dedicated_host: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    birthday_gift_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    perks: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


class DailyCheckIn(Base):
    __tablename__ = "daily_checkins"
    __table_args__ = (
        UniqueConstraint("user_id", "checkin_date", name="uq_daily_checkins_user_date"),
        Index("ix_daily_checkins_user_date_desc", "user_id", desc("checkin_date")),
        CheckConstraint("streak_day >= 1 AND streak_day <= 7", name="ck_daily_checkins_streak_range"),
        CheckConstraint("reward_bdt >= 0", name="ck_daily_checkins_reward_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    checkin_date: Mapped[date] = mapped_column(Date, nullable=False)
    streak_day: Mapped[int] = mapped_column(Integer, nullable=False)
    reward_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    deposit_bdt_at_claim: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    wager_bdt_at_claim: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship("User")


class RebateClaim(Base):
    __tablename__ = "rebate_claims"
    __table_args__ = (
        Index("ix_rebate_claims_user_date", "user_id", desc("rebate_date")),
        CheckConstraint("total_bdt >= 0", name="ck_rebate_claims_total_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    rebate_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    live_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    sports_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    poker_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    fish_bdt: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    total_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship("User")

