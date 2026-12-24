import uuid
from datetime import datetime
from typing import TYPE_CHECKING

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
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.innings import Innings
    from app.models.match import Match


class Ball(Base):
    __tablename__ = "balls"
    __table_args__ = (
        UniqueConstraint("match_id", "seq", name="uq_balls_match_seq"),
        CheckConstraint("seq > 0", name="positive_sequence"),
        CheckConstraint("over_number > 0", name="positive_over_number"),
        CheckConstraint("ball_number BETWEEN 1 AND 6", name="valid_ball_number"),
        CheckConstraint("batter_runs >= 0", name="nonnegative_batter_runs"),
        CheckConstraint("extras >= 0", name="nonnegative_extras"),
        CheckConstraint("total_runs >= 0", name="nonnegative_total_runs"),
        CheckConstraint(
            "total_runs = batter_runs + extras",
            name="total_runs_match_components",
        ),
        Index("ix_balls_innings_over_number", "innings_id", "over_number", "ball_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("matches.id", ondelete="RESTRICT"), nullable=False
    )
    innings_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("innings.id", ondelete="RESTRICT"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    over_number: Mapped[int] = mapped_column(Integer, nullable=False)
    ball_number: Mapped[int] = mapped_column(Integer, nullable=False)
    batter: Mapped[str] = mapped_column(String(120), nullable=False)
    bowler: Mapped[str] = mapped_column(String(120), nullable=False)
    batter_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    extras: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_runs: Mapped[int] = mapped_column(Integer, nullable=False)
    extra_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_legal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_wicket: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    dismissal_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    commentary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    match: Mapped["Match"] = relationship(back_populates="balls")
    innings: Mapped["Innings"] = relationship(back_populates="balls")
