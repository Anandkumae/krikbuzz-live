from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.scoring import InningsScorecard


class BallCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: UUID
    innings_id: UUID
    seq: int = Field(gt=0)
    over_number: int = Field(gt=0)
    ball_number: int = Field(ge=1, le=6)
    batter: str = Field(min_length=1, max_length=120)
    bowler: str = Field(min_length=1, max_length=120)
    batter_runs: int = Field(default=0, ge=0)
    extras: int = Field(default=0, ge=0)
    total_runs: int = Field(ge=0)
    extra_type: str | None = Field(default=None, max_length=30)
    is_legal: bool = True
    is_wicket: bool = False
    dismissal_type: str | None = Field(default=None, max_length=40)
    commentary: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def total_matches_components(self) -> "BallCreate":
        if self.total_runs != self.batter_runs + self.extras:
            raise ValueError("total_runs must equal batter_runs plus extras")
        return self


class BallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    type: Literal["ball"] = "ball"
    id: UUID
    match_id: UUID
    innings_id: UUID
    innings_number: int
    cycle_number: int
    seq: int
    over_number: int
    ball_number: int
    batter: str
    bowler: str
    batter_runs: int
    extras: int
    total_runs: int
    extra_type: str | None
    is_legal: bool
    is_wicket: bool
    dismissal_type: str | None
    commentary: str | None
    created_at: datetime


class BallBroadcast(BallRead):
    score: InningsScorecard
