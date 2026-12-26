import logging
import time
from datetime import datetime, timezone
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, settings

logger = logging.getLogger(__name__)

AI_HITS_KEY_PREFIX = "krikbuzz:ai:hits:"
AI_COMMENTARY_HITS_KEY_PREFIX = "krikbuzz:ai:commentary_hits:"
HITS_KEY_TTL_SECONDS = 48 * 3600

FeatureKind = Literal["commentary", "interactive"]


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class AIBudgetManager:
    """Shared quota planner & exponential-backoff circuit breaker for AI calls.

    Strategy:
    - Reserves daily budget for interactive features (Ask the Match, Chat Moderation,
      Innings Summaries) by capping background commentary lower than the total budget.
    - Enforces minimum pacing between automatic commentary calls (RPM protection).
    - Persists daily usage counters in Redis (with in-memory fallback) so server
      restarts do not reset daily consumption.
    - Applies exponential cooldown on consecutive HTTP 429s:
      base -> base*3 -> base*9 -> capped at max_cooldown (default 60s -> 180s -> 540s -> 1800s).
      Resets immediately on the first successful response.
    """

    def __init__(
        self,
        redis: Redis | None = None,
        *,
        config: Settings | None = None,
    ) -> None:
        self.redis = redis
        self.config = config or settings
        self._memory_total_hits: dict[str, int] = {}
        self._memory_commentary_hits: dict[str, int] = {}
        self._cooldown_until: float = 0.0
        self._consecutive_429s: int = 0
        self._last_commentary_call_at: float = 0.0

    def cooldown_remaining_seconds(self) -> int:
        return max(0, int(self._cooldown_until - time.monotonic()))

    async def _read_counter(self, prefix: str, memory: dict[str, int]) -> int:
        day = _today_utc()
        mem = memory.get(day, 0)
        if self.redis is not None:
            try:
                raw = await self.redis.get(f"{prefix}{day}")
                if raw is not None:
                    return max(mem, int(raw))
            except (RedisError, OSError, ValueError):
                pass
        return mem

    async def _increment_counter(self, prefix: str, memory: dict[str, int]) -> int:
        day = _today_utc()
        current = memory.get(day, 0) + 1
        memory[day] = current
        if self.redis is not None:
            try:
                key = f"{prefix}{day}"
                val = await self.redis.incr(key)
                if val == 1:
                    await self.redis.expire(key, HITS_KEY_TTL_SECONDS)
                memory[day] = max(current, int(val))
                return memory[day]
            except (RedisError, OSError, ValueError):
                pass
        return current

    async def can_call_commentary(self) -> tuple[bool, str | None]:
        """Check cooldown, daily budget reservation, and RPM pacing before a commentary call."""
        remaining = self.cooldown_remaining_seconds()
        if remaining > 0:
            return False, f"Rate-limit cooldown active ({remaining}s remaining)"

        total_hits = await self._read_counter(
            AI_HITS_KEY_PREFIX, self._memory_total_hits
        )
        if total_hits >= self.config.ai_daily_budget:
            return (
                False,
                f"Daily AI budget reached ({total_hits}/{self.config.ai_daily_budget})",
            )

        commentary_hits = await self._read_counter(
            AI_COMMENTARY_HITS_KEY_PREFIX, self._memory_commentary_hits
        )
        if commentary_hits >= self.config.ai_commentary_daily_budget:
            return (
                False,
                f"Daily commentary AI budget reached ({commentary_hits}/{self.config.ai_commentary_daily_budget}); reserved remainder for interactive features",
            )

        min_interval = self.config.ai_commentary_min_interval_seconds
        if min_interval > 0 and self._last_commentary_call_at > 0:
            elapsed = time.monotonic() - self._last_commentary_call_at
            if elapsed < min_interval:
                return (
                    False,
                    f"Commentary pacing active (next AI call in {int(min_interval - elapsed) + 1}s)",
                )

        return True, None

    async def mark_call_started(self, kind: FeatureKind) -> None:
        await self._increment_counter(AI_HITS_KEY_PREFIX, self._memory_total_hits)
        if kind == "commentary":
            self._last_commentary_call_at = time.monotonic()
            await self._increment_counter(
                AI_COMMENTARY_HITS_KEY_PREFIX, self._memory_commentary_hits
            )

    def record_success(self) -> None:
        if self._consecutive_429s > 0:
            logger.info("Gemini AI recovered after rate-limit cooldown; resetting backoff.")
        self._consecutive_429s = 0
        self._cooldown_until = 0.0

    def record_rate_limit(self, retry_after_seconds: float = 0.0) -> float:
        self._consecutive_429s += 1
        base = self.config.ai_rate_limit_cooldown_seconds
        max_cd = self.config.ai_rate_limit_max_cooldown_seconds
        escalated = min(max_cd, base * (3 ** (self._consecutive_429s - 1)))
        cooldown = max(escalated, retry_after_seconds)
        self._cooldown_until = time.monotonic() + cooldown
        logger.warning(
            "AI rate-limited (429 #%d); pausing background AI commentary for %.0fs.",
            self._consecutive_429s,
            cooldown,
        )
        return cooldown

    async def snapshot(self) -> dict[str, int]:
        total = await self._read_counter(AI_HITS_KEY_PREFIX, self._memory_total_hits)
        comm = await self._read_counter(
            AI_COMMENTARY_HITS_KEY_PREFIX, self._memory_commentary_hits
        )
        return {
            "hits_today": total,
            "daily_budget": self.config.ai_daily_budget,
            "commentary_hits_today": comm,
            "commentary_daily_budget": self.config.ai_commentary_daily_budget,
            "cooldown_remaining_seconds": self.cooldown_remaining_seconds(),
            "consecutive_429s": self._consecutive_429s,
        }
