from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat_message import ChatMessageEventPayload
from app.schemas.leaderboard import LeaderboardEntry


class RealtimeBallEvent(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    type: Literal["ball"] = "ball"
    seq: int = Field(gt=0)
    match_id: str = Field(alias="matchId", min_length=1)
    innings: int = Field(ge=1)
    over: int = Field(ge=1)
    ball: int = Field(ge=1, le=6)
    runs: int = Field(ge=0)
    wicket: bool
    timestamp: datetime


class RealtimeLeaderboardEvent(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    type: Literal["leaderboard"] = "leaderboard"
    event_id: UUID = Field(alias="eventId")
    match_id: str = Field(alias="matchId", min_length=1)
    seq: int = Field(gt=0)
    leaderboard: list[LeaderboardEntry]


class RealtimeCommentaryEvent(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    type: Literal["commentary"] = "commentary"
    event_id: UUID = Field(alias="eventId")
    match_id: str = Field(alias="matchId", min_length=1)
    ball_id: UUID = Field(alias="ballId")
    seq: int = Field(gt=0)
    innings: int = Field(ge=1)
    over: int = Field(ge=1)
    ball: int = Field(ge=1, le=6)
    commentary: str = Field(min_length=1, max_length=500)
    source: Literal["ai", "fallback"]
    timestamp: datetime


class RealtimeChatEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["chat"] = "chat"
    message: ChatMessageEventPayload
