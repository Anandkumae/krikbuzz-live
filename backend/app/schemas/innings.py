from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class InningsCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: UUID
    innings_number: int = Field(gt=0)
    cycle_number: int = Field(default=1, gt=0)
    batting_team: str = Field(min_length=1, max_length=120)
    bowling_team: str = Field(min_length=1, max_length=120)
    status: str = Field(default="pending", min_length=1, max_length=30)


class InningsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    match_id: UUID
    innings_number: int
    cycle_number: int
    batting_team: str
    bowling_team: str
    status: str
