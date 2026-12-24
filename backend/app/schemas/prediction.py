from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PredictionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    innings: int = Field(ge=1)
    over: int = Field(ge=1)
    bucket: Literal["0-5", "6-10", "11+"]


class PredictionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    innings: int
    over: int
    bucket: Literal["0-5", "6-10", "11+"]
    points: int
    created_at: datetime
