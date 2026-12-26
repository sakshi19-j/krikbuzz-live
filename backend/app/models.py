from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, func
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    balls: Mapped[list[Ball]] = relationship(
        back_populates="match", cascade="all, delete-orphan"
    )


class Ball(Base):
    __tablename__ = "balls"
    __table_args__ = (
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
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    match: Mapped[Match] = relationship(back_populates="balls")

    @property
    def total_runs(self) -> int:
        return self.bat_runs + self.extra_runs
