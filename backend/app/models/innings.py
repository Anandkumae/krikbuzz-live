import uuid
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.ball import Ball
    from app.models.match import Match
    from app.models.prediction import Prediction


class Innings(Base):
    __tablename__ = "innings"
    __table_args__ = (
        UniqueConstraint(
            "match_id",
            "innings_number",
            "cycle_number",
            name="uq_innings_match_number_cycle",
        ),
        CheckConstraint("innings_number > 0", name="positive_innings_number"),
        CheckConstraint("cycle_number > 0", name="positive_cycle_number"),
        CheckConstraint("striker_index >= 0", name="nonnegative_striker_index"),
        CheckConstraint("non_striker_index >= 0", name="nonnegative_non_striker_index"),
        CheckConstraint("next_batter_index >= 2", name="valid_next_batter_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("matches.id", ondelete="RESTRICT"), nullable=False
    )
    innings_number: Mapped[int] = mapped_column(Integer, nullable=False)
    cycle_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    batting_team: Mapped[str] = mapped_column(String(120), nullable=False)
    bowling_team: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending", server_default="pending")
    striker_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    non_striker_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    next_batter_index: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default="2")

    match: Mapped["Match"] = relationship(back_populates="innings")
    balls: Mapped[list["Ball"]] = relationship(back_populates="innings")
    predictions: Mapped[list["Prediction"]] = relationship(back_populates="innings")
