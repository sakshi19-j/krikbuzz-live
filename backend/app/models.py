from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class UserRole(StrEnum):
    FAN = "fan"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('fan', 'admin')", name="ck_users_role"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=UserRole.FAN.value)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Match(Base):
    __tablename__ = "matches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    home_team: Mapped[str] = mapped_column(String(80))
    away_team: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="live")
    current_loop: Mapped[int] = mapped_column(Integer, default=0)
    last_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_chat_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_commentary_seq: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0"
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    balls: Mapped[list[Ball]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )


class Ball(Base):
    __tablename__ = "balls"
    __table_args__ = (
        Index("ix_balls_match_loop_seq", "match_id", "loop_no", "seq"),
        CheckConstraint("seq > 0", name="ck_balls_seq_positive"),
        CheckConstraint("loop_no >= 0", name="ck_balls_loop_nonnegative"),
        CheckConstraint("innings >= 1", name="ck_balls_innings_positive"),
        CheckConstraint("over >= 1", name="ck_balls_over_positive"),
        CheckConstraint("bat_runs >= 0", name="ck_balls_bat_runs_nonnegative"),
        CheckConstraint("extra_runs >= 0", name="ck_balls_extra_runs_nonnegative"),
        CheckConstraint("runs_completed >= 0", name="ck_balls_runs_completed_nonnegative"),
    )

    match_id: Mapped[str] = mapped_column(
        ForeignKey("matches.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    loop_no: Mapped[int] = mapped_column(Integer, index=True)
    innings: Mapped[int] = mapped_column(Integer)
    over: Mapped[int] = mapped_column(Integer)
    legal_ball_number: Mapped[int] = mapped_column(Integer)
    batter: Mapped[str] = mapped_column(String(80))
    bowler: Mapped[str] = mapped_column(String(80))
    bat_runs: Mapped[int] = mapped_column(Integer)
    extra_runs: Mapped[int] = mapped_column(Integer, default=0)
    extra_type: Mapped[str] = mapped_column(String(16), default="none")
    runs_completed: Mapped[int] = mapped_column(Integer, default=0)
    wicket: Mapped[bool] = mapped_column(Boolean, default=False)
    template_commentary: Mapped[str | None] = mapped_column(String(240), nullable=True)
    ai_commentary: Mapped[str | None] = mapped_column(String(240), nullable=True)
    ai_commentary_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commentary_claim_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    commentary_claimed_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    commentary_retry_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    match: Mapped[Match] = relationship(back_populates="balls")

    @property
    def total_runs(self) -> int:
        return self.bat_runs + self.extra_runs


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        UniqueConstraint(
            "match_id",
            "loop_no",
            "innings",
            "over",
            "user_id",
            name="uq_predictions_user_over_loop",
        ),
        CheckConstraint("innings >= 1", name="ck_predictions_innings_positive"),
        CheckConstraint("over >= 1", name="ck_predictions_over_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"))
    loop_no: Mapped[int] = mapped_column(Integer)
    innings: Mapped[int] = mapped_column(Integer)
    over: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    bucket: Mapped[str] = mapped_column(String(8))
    points: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        UniqueConstraint("match_id", "seq", name="uq_chat_messages_match_seq"),
        Index("ix_chat_messages_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(ForeignKey("matches.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    loop_no: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
