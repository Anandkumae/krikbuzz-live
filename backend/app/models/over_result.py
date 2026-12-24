import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OverResult(Base):
    __tablename__ = "over_results"
    __table_args__ = (
        UniqueConstraint(
            "innings_id",
            "over_number",
            name="uq_over_results_innings_over",
        ),
        CheckConstraint("seq > 0", name="positive_sequence"),
        CheckConstraint("over_number > 0", name="positive_over_number"),
        CheckConstraint("total_runs >= 0", name="nonnegative_total_runs"),
        CheckConstraint("actual_bucket IN ('0-5', '6-10', '11+')", name="valid_bucket"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    match_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("matches.id", ondelete="RESTRICT"),
        nullable=False,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    innings_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("innings.id", ondelete="RESTRICT"),
        nullable=False,
    )
    over_number: Mapped[int] = mapped_column(Integer, nullable=False)
    total_runs: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_bucket: Mapped[str] = mapped_column(String(5), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
