from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LeaderboardEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1)
    user_id: UUID
    display_name: str
    total_points: int = Field(ge=0)
    correct_predictions: int = Field(ge=0)
    total_predictions: int = Field(ge=0)


LeaderboardResponse = list[LeaderboardEntry]
