import asyncio
import json
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderError,
    AIProviderTimeoutError,
)
from app.services.ai.prompts import MODERATION_SYSTEM_PROMPT

logger = logging.getLogger(__name__)

ModerationCategory = Literal["abuse", "harassment", "threats", "hate_speech"]

_RATE_LIMIT_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now - window
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  return 0
end
redis.call('ZADD', key, now, member)
redis.call('EXPIRE', key, math.ceil(window) + 1)
return 1
"""


class ModerationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool
    categories: list[ModerationCategory] = Field(default_factory=list)
    reason: str = ""
    status: Literal["approved", "blocked", "unavailable"] = "approved"


class _ProviderModerationPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    allowed: bool
    categories: list[ModerationCategory] = Field(default_factory=list)
    reason: str = ""


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class ModerationService:
    """Evaluates fan chat messages with a safe fail-closed failure policy."""

    def __init__(
        self,
        provider: AIProvider | None,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = (
            settings.ai_timeout_seconds if timeout_seconds is None else timeout_seconds
        )

    async def moderate_message(self, text: str) -> ModerationResult:
        cleaned = text.strip()
        if not cleaned:
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Message must not be empty.",
                status="blocked",
            )

        if self.provider is None:
            logger.error(
                "Chat moderation provider is not configured; failing closed"
            )
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Moderation service is unavailable.",
                status="unavailable",
            )

        user_prompt = (
            "Evaluate the following fan chat message for abuse, harassment, "
            "threats, and hate speech:\n"
            f"{json.dumps({'message': cleaned})}"
        )

        try:
            response = await self.provider.generate_text(
                system_prompt=MODERATION_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=0.0,
                max_output_tokens=150,
                timeout_seconds=self.timeout_seconds,
                json_mode=True,
            )
        except AIProviderTimeoutError:
            logger.warning(
                "Chat moderation timed out after %.2fs; failing closed",
                self.timeout_seconds,
            )
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Moderation request timed out.",
                status="unavailable",
            )
        except AIProviderError as exc:
            logger.warning(
                "Chat moderation provider error (%s); failing closed",
                exc,
            )
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Moderation service is unavailable.",
                status="unavailable",
            )
        except Exception:
            logger.exception("Unexpected chat moderation error; failing closed")
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Moderation service is unavailable.",
                status="unavailable",
            )

        try:
            raw_json = _strip_json_fences(response.text)
            payload = _ProviderModerationPayload.model_validate_json(raw_json)
        except (ValidationError, ValueError):
            logger.warning(
                "Chat moderation returned malformed JSON; failing closed"
            )
            return ModerationResult(
                allowed=False,
                categories=[],
                reason="Moderation returned an invalid decision.",
                status="unavailable",
            )

        if not payload.allowed or payload.categories:
            return ModerationResult(
                allowed=False,
                categories=payload.categories,
                reason=payload.reason or "Message blocked by moderation policy.",
                status="blocked",
            )

        return ModerationResult(
            allowed=True,
            categories=[],
            reason=payload.reason or "Approved.",
            status="approved",
        )


class ChatRateLimiter:
    """Sliding-window rate limiter enforcing 5 messages per 10 seconds per user."""

    def __init__(
        self,
        redis: Redis | None = None,
        *,
        max_messages: int | None = None,
        window_seconds: int | None = None,
    ) -> None:
        self.redis = redis
        self.max_messages = (
            settings.chat_rate_limit_max_messages
            if max_messages is None
            else max_messages
        )
        self.window_seconds = (
            settings.chat_rate_limit_window_seconds
            if window_seconds is None
            else window_seconds
        )
        self._memory_lock = asyncio.Lock()
        self._memory_windows: dict[str, deque[float]] = {}

    async def allow(self, user_id: uuid.UUID | str) -> bool:
        key = f"krikbuzz:chat:ratelimit:{user_id}"
        now = time.time()

        if self.redis is not None:
            try:
                eval_call = cast(
                    Awaitable[Any],
                    self.redis.eval(
                        _RATE_LIMIT_LUA,
                        1,
                        key,
                        str(now),
                        str(self.window_seconds),
                        str(self.max_messages),
                        f"{now}:{uuid.uuid4()}",
                    ),
                )
                allowed = await eval_call
                return bool(int(allowed))
            except (RedisError, OSError):
                logger.warning(
                    "Redis rate limiter unavailable; falling back to local memory window"
                )

        async with self._memory_lock:
            cutoff = now - self.window_seconds
            window = self._memory_windows.setdefault(key, deque())
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= self.max_messages:
                return False
            window.append(now)
            return True
