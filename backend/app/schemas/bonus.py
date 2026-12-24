from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PushSubscriptionKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(min_length=1, max_length=512)
    auth: str = Field(min_length=1, max_length=256)


class PushSubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushSubscriptionKeys


class PushSubscriptionDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=2048)


class PushSubscriptionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    match_id: UUID
    endpoint: str
    created_at: datetime


class VapidPublicKeyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public_key: str | None


class InningsSummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    match_id: UUID
    innings_id: UUID
    innings_number: int
    cycle_number: int
    batting_team: str
    bowling_team: str
    score_line: str
    highlights: list[str]
    source: Literal["ai", "fallback"]
    model: str | None = None
    created_at: datetime
