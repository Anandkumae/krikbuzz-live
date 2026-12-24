import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

if TYPE_CHECKING:
    from app.models.ball import Ball
    from app.models.chat_message import ChatMessage
    from app.models.innings import Innings
    from app.models.prediction import Prediction


class Match(Base):
    __tablename__ = "matches"
    __table_args__ = (
        CheckConstraint(
            "current_innings IS NULL OR current_innings > 0",
            name="valid_current_innings",
        ),
        CheckConstraint("current_cycle > 0", name="positive_current_cycle"),
        CheckConstraint("last_ball_seq >= 0", name="nonnegative_last_ball_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    team_a: Mapped[str] = mapped_column(String(120), nullable=False)
    team_b: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="scheduled", server_default="scheduled")
    current_innings: Mapped[int | None] = mapped_column(Integer, nullable=True)
    current_cycle: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    last_ball_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    innings: Mapped[list["Innings"]] = relationship(back_populates="match")
    balls: Mapped[list["Ball"]] = relationship(back_populates="match")
    predictions: Mapped[list["Prediction"]] = relationship(back_populates="match")
    chat_messages: Mapped[list["ChatMessage"]] = relationship(back_populates="match")
