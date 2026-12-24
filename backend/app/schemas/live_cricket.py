from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LiveCricketMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    series: str
    match_type: str
    match_state: Literal["live", "fixture", "result"]
    status: str
    team_1: str
    team_2: str
    team_1_score: str = ""
    team_2_score: str = ""
    team_1_img: str | None = None
    team_2_img: str | None = None
    date_time_gmt: str | None = None


class LiveCricketQuota(BaseModel):
    model_config = ConfigDict(extra="forbid")

    configured: bool
    hits_today: int = Field(ge=0)
    daily_limit: int = Field(ge=1)
    hits_limit: int = Field(ge=1)
    remaining_safe_hits: int = Field(ge=0)
    cache_ttl_seconds: int = Field(ge=1)
    cooldown_seconds: int = Field(ge=1)
    quota_exhausted: bool = False
    next_sync_at: datetime | None = None


class LiveCricketFeedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    matches: list[LiveCricketMatch]
    quota: LiveCricketQuota
    fetched_at: datetime | None = None
    from_cache: bool
    is_stale: bool = False
    message: str | None = None
