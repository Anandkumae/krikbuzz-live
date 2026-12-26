import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable
from typing import Any, cast

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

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


def get_client_ip(request: Request) -> str:
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


class SlidingWindowRateLimiter:
    """Atomic Redis sliding-window rate limiter with safe in-memory fallback."""

    def __init__(
        self,
        redis: Redis | None = None,
        *,
        namespace: str,
        max_requests: int,
        window_seconds: int,
    ) -> None:
        self.redis = redis
        self.namespace = namespace
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = asyncio.Lock()
        self._memory: dict[str, deque[float]] = {}

    async def allow(self, identifier: str) -> bool:
        key = f"krikbuzz:rl:{self.namespace}:{identifier}"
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
                        str(self.max_requests),
                        f"{now}:{uuid.uuid4()}",
                    ),
                )
                allowed = await eval_call
                return bool(int(allowed))
            except (RedisError, OSError):
                logger.warning(
                    "Redis rate limiter (%s) unavailable; falling back to local memory",
                    self.namespace,
                )

        async with self._lock:
            cutoff = now - self.window_seconds
            bucket = self._memory.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True
