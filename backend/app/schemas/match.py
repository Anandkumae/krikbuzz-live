from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.scoring import InningsScorecard


class MatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    team_a: str = Field(min_length=1, max_length=120)
    team_b: str = Field(min_length=1, max_length=120)


class MatchRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    team_a: str
    team_b: str
    status: str
    current_innings: int | None
    current_cycle: int
    score: InningsScorecard | None
    created_at: datetime
