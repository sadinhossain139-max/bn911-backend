from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import (
    GameBadge,
    GameCategory,
    GameSessionStatus,
    Volatility,
)

if TYPE_CHECKING:
    from app.models.user import User


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]  # type: ignore[attr-defined]


class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        CheckConstraint("rtp > 0 AND rtp <= 100", name="ck_games_rtp_range"),
        CheckConstraint("min_bet_bdt >= 0", name="ck_games_min_bet_non_negative"),
        CheckConstraint("max_bet_bdt >= min_bet_bdt", name="ck_games_max_ge_min"),
        Index("ix_games_category_active", "category", "is_active"),
        Index("ix_games_provider_slug", "provider_slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    aggregator_game_id: Mapped[str] = mapped_column(
        String(120), unique=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(80), nullable=False)
    provider_slug: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[GameCategory] = mapped_column(
        SAEnum(GameCategory, name="game_category_enum", values_callable=_enum_values),
        nullable=False,
    )
    thumbnail_url: Mapped[str] = mapped_column(Text, nullable=False)
    accent_color: Mapped[str] = mapped_column(String(16), nullable=False)
    rtp: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    volatility: Mapped[Volatility] = mapped_column(
        SAEnum(Volatility, name="volatility_enum", values_callable=_enum_values),
        nullable=False,
    )
    badge: Mapped[GameBadge | None] = mapped_column(
        SAEnum(GameBadge, name="game_badge_enum", values_callable=_enum_values),
        nullable=True,
    )
    is_featured: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_popular: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    min_bet_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    max_bet_bdt: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rules_summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    sessions: Mapped[list[GameSession]] = relationship(back_populates="game")


class GameSession(Base):
    __tablename__ = "game_sessions"
    __table_args__ = (
        Index("ix_game_sessions_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    session_token: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    game_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("games.id", ondelete="RESTRICT"),
        nullable=False,
    )
    aggregator_session_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    launch_url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[GameSessionStatus] = mapped_column(
        SAEnum(
            GameSessionStatus,
            name="game_session_status_enum",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=GameSessionStatus.ACTIVE,
        server_default=GameSessionStatus.ACTIVE.value,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="game_sessions")
    game: Mapped[Game] = relationship(back_populates="sessions")


class CrashRound(Base):
    __tablename__ = "crash_rounds"
    __table_args__ = (
        CheckConstraint("multiplier >= 1.00", name="ck_crash_rounds_multiplier_ge_1"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    round_number: Mapped[int] = mapped_column(
        BigInteger, unique=True, nullable=False, index=True
    )
    multiplier: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    provider_round_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
