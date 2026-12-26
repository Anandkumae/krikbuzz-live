import ipaddress
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


def validate_push_endpoint_url(value: str) -> str:
    """Reject non-HTTPS and internal/private/loopback URLs to prevent SSRF."""
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Push endpoint must be a valid HTTPS URL")

    host = parsed.hostname.lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(
        (".local", ".internal", ".localhost")
    ):
        raise ValueError("Push endpoint hostname is not allowed")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return url

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise ValueError("Push endpoint IP address is not allowed")
    return url


class PushSubscriptionKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")

    p256dh: str = Field(min_length=1, max_length=512)
    auth: str = Field(min_length=1, max_length=256)


class PushSubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=2048)
    keys: PushSubscriptionKeys

    @field_validator("endpoint")
    @classmethod
    def check_endpoint(cls, value: str) -> str:
        return validate_push_endpoint_url(value)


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
