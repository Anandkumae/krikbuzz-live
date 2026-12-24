from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PredictionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    match_id: UUID
    innings_id: UUID
    over_number: int = Field(gt=0)
    bucket: Literal["0-5", "6-10", "11+"]


class PredictionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    match_id: UUID
    innings_id: UUID
    over_number: int
    bucket: Literal["0-5", "6-10", "11+"]
    points: int
    created_at: datetime
