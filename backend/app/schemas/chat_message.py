import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

_HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
_CONTROL_CHAR_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\ufeff]")


def sanitize_chat_text(raw: str) -> str:
    """Strip unsafe control characters and HTML tags while preserving normal fan text."""
    cleaned = _CONTROL_CHAR_PATTERN.sub("", raw)
    cleaned = _HTML_TAG_PATTERN.sub("", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned


class ChatMessageCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"text": "Great shot!"}},
    )

    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text")
    @classmethod
    def sanitize_and_validate_text(cls, value: str) -> str:
        sanitized = sanitize_chat_text(value)
        if not sanitized:
            raise ValueError("Chat message must contain valid non-empty text")
        return sanitized


class ChatMessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    match_id: UUID
    text: str
    moderation_status: str
    created_at: datetime


class ChatMessageEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    user_id: UUID
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=2000)
    created_at: datetime
