import asyncio
import logging
import secrets
from typing import Protocol

from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

RENEW_LOCK_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("pexpire", KEYS[1], ARGV[2])
end
return 0
"""
RELEASE_LOCK_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


class SimulatorAlreadyRunningError(RuntimeError):
    pass


class SimulatorLockLostError(RuntimeError):
    pass


class RedisLockClient(Protocol):
    async def set(self, name: str, value: str, **kwargs: object) -> object: ...

    async def eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: object,
    ) -> object: ...


class LeaderLock(Protocol):
    async def acquire(self) -> bool: ...

    async def renew_until_stopped(
        self,
        stop_event: asyncio.Event,
        lost_event: asyncio.Event,
    ) -> None: ...

    async def release(self) -> None: ...


class RedisLeaderLock:
    def __init__(
        self,
        redis: RedisLockClient,
        *,
        key: str,
        ttl_seconds: int,
    ) -> None:
        self.redis = redis
        self.key = key
        self.ttl_seconds = ttl_seconds
        self.token = secrets.token_urlsafe(32)
        self._acquired = False

    async def acquire(self) -> bool:
        self._acquired = bool(
            await self.redis.set(
                self.key,
                self.token,
                nx=True,
                px=self.ttl_seconds * 1000,
            )
        )
        return self._acquired

    async def renew_until_stopped(
        self,
        stop_event: asyncio.Event,
        lost_event: asyncio.Event,
    ) -> None:
        interval = self.ttl_seconds / 3
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                return
            except TimeoutError:
                pass

            try:
                renewed = await self.redis.eval(
                    RENEW_LOCK_SCRIPT,
                    1,
                    self.key,
                    self.token,
                    self.ttl_seconds * 1000,
                )
            except RedisError:
                logger.exception("Redis simulator lock renewal failed")
                lost_event.set()
                return
            if renewed != 1:
                logger.error("Simulator lost its Redis leader lock")
                lost_event.set()
                return

    async def release(self) -> None:
        if not self._acquired:
            return
        try:
            await self.redis.eval(RELEASE_LOCK_SCRIPT, 1, self.key, self.token)
        except RedisError:
            logger.exception("Could not release Redis simulator lock")
        finally:
            self._acquired = False
