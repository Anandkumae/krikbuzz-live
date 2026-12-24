import asyncio
import logging
from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.user import User
from app.schemas.simulator import SimulateAction, SimulateResponse
from app.simulator.engine import Simulator, run_locked_loop
from app.simulator.lock import RedisLeaderLock, SimulatorAlreadyRunningError

logger = logging.getLogger("krikbuzz.simulator.control")


def simulator_lock_key(match_slug: str) -> str:
    return f"krikbuzz:simulator:{match_slug}:leader"


@dataclass(slots=True)
class _ManagedSimulator:
    stop_event: asyncio.Event
    task: asyncio.Task[None]


class SimulatorControlService:
    """Safe admin control over match simulation using the shared Redis leader lock.

    Never creates a competing simulator process alongside `python -m app.simulator.engine`.
    Never accepts client-supplied sequence numbers.
    """

    def __init__(
        self,
        redis: Redis | None,
        *,
        session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
        lock_ttl_seconds: int | None = None,
        interval_seconds: float | None = None,
    ) -> None:
        self.redis = redis
        self.session_factory = session_factory
        self.lock_ttl_seconds = (
            settings.simulator_lock_ttl_seconds
            if lock_ttl_seconds is None
            else lock_ttl_seconds
        )
        self.interval_seconds = (
            settings.simulator_interval_seconds
            if interval_seconds is None
            else interval_seconds
        )
        self._guard = asyncio.Lock()
        self._tasks: dict[str, _ManagedSimulator] = {}

    def _prune_finished(self) -> None:
        finished = [
            slug for slug, entry in self._tasks.items() if entry.task.done()
        ]
        for slug in finished:
            self._tasks.pop(slug, None)

    def _make_lock(self, match_slug: str) -> RedisLeaderLock:
        if self.redis is None:
            raise RuntimeError("Redis is required for distributed simulator locking")
        return RedisLeaderLock(
            self.redis,
            key=simulator_lock_key(match_slug),
            ttl_seconds=self.lock_ttl_seconds,
        )

    async def execute(
        self,
        *,
        match_slug: str,
        action: SimulateAction,
        admin_user: User,
    ) -> SimulateResponse:
        if action == "status":
            return await self._status(match_slug=match_slug, admin_user=admin_user)
        if action == "stop":
            return await self._stop(match_slug=match_slug, admin_user=admin_user)
        if action == "start":
            return await self._start(match_slug=match_slug, admin_user=admin_user)
        return await self._step(match_slug=match_slug, admin_user=admin_user)

    async def _is_lock_held(self, match_slug: str) -> bool:
        if self.redis is None:
            return False
        exists = await self.redis.exists(simulator_lock_key(match_slug))
        return bool(exists)

    async def _status(
        self,
        *,
        match_slug: str,
        admin_user: User,
    ) -> SimulateResponse:
        async with self._guard:
            self._prune_finished()
            managed = match_slug in self._tasks
        running = managed or await self._is_lock_held(match_slug)
        logger.info(
            "Admin simulator action: user_id=%s email=%s match=%s action=status running=%s",
            admin_user.id,
            admin_user.email,
            match_slug,
            running,
        )
        return SimulateResponse(
            match_id=match_slug,
            action="status",
            status="running" if running else "idle",
            message=(
                "Simulator is currently running for this match."
                if running
                else "Simulator is idle for this match."
            ),
        )

    async def _step(
        self,
        *,
        match_slug: str,
        admin_user: User,
    ) -> SimulateResponse:
        async with self._guard:
            self._prune_finished()
            if match_slug in self._tasks:
                raise SimulatorAlreadyRunningError(
                    "A simulator instance is already running for this match"
                )

        lock = self._make_lock(match_slug)
        acquired = await lock.acquire()
        if not acquired:
            raise SimulatorAlreadyRunningError(
                "A simulator instance is already running for this match"
            )
        try:
            simulator = Simulator(
                session_factory=self.session_factory,
                match_slug=match_slug,
            )
            ball = await simulator.tick_once()
        finally:
            await lock.release()

        logger.info(
            "Admin simulator action: user_id=%s email=%s match=%s action=step seq=%s",
            admin_user.id,
            admin_user.email,
            match_slug,
            ball.seq,
        )
        return SimulateResponse(
            match_id=match_slug,
            action="step",
            status="completed",
            seq=ball.seq,
            ball=ball,
            message=f"Simulated delivery seq {ball.seq}.",
        )

    async def _start(
        self,
        *,
        match_slug: str,
        admin_user: User,
    ) -> SimulateResponse:
        async with self._guard:
            self._prune_finished()
            if match_slug in self._tasks:
                raise SimulatorAlreadyRunningError(
                    "A simulator instance is already running for this match"
                )
            if await self._is_lock_held(match_slug):
                raise SimulatorAlreadyRunningError(
                    "A simulator instance is already running for this match"
                )

            stop_event = asyncio.Event()
            lock = self._make_lock(match_slug)
            simulator = Simulator(
                session_factory=self.session_factory,
                match_slug=match_slug,
            )

            async def _runner() -> None:
                try:
                    await run_locked_loop(
                        stop_event,
                        simulator.tick_once,
                        lock,
                        interval_seconds=self.interval_seconds,
                    )
                except SimulatorAlreadyRunningError:
                    logger.warning(
                        "Managed simulator for %s aborted because lock is already held",
                        match_slug,
                    )
                except Exception:
                    logger.exception(
                        "Managed simulator loop failed for match %s",
                        match_slug,
                    )

            task = asyncio.create_task(_runner())
            self._tasks[match_slug] = _ManagedSimulator(
                stop_event=stop_event,
                task=task,
            )

        logger.info(
            "Admin simulator action: user_id=%s email=%s match=%s action=start status=started",
            admin_user.id,
            admin_user.email,
            match_slug,
        )
        return SimulateResponse(
            match_id=match_slug,
            action="start",
            status="started",
            message="Simulator started under distributed Redis leader lock.",
        )

    async def _stop(
        self,
        *,
        match_slug: str,
        admin_user: User,
    ) -> SimulateResponse:
        async with self._guard:
            self._prune_finished()
            entry = self._tasks.pop(match_slug, None)

        if entry is not None:
            entry.stop_event.set()
            try:
                await asyncio.wait_for(entry.task, timeout=5)
            except TimeoutError:
                entry.task.cancel()
                await asyncio.gather(entry.task, return_exceptions=True)
            logger.info(
                "Admin simulator action: user_id=%s email=%s match=%s action=stop status=stopped",
                admin_user.id,
                admin_user.email,
                match_slug,
            )
            return SimulateResponse(
                match_id=match_slug,
                action="stop",
                status="stopped",
                message="Managed simulator stopped cleanly.",
            )

        external_running = await self._is_lock_held(match_slug)
        logger.info(
            "Admin simulator action: user_id=%s email=%s match=%s action=stop status=%s",
            admin_user.id,
            admin_user.email,
            match_slug,
            "running" if external_running else "idle",
        )
        if external_running:
            return SimulateResponse(
                match_id=match_slug,
                action="stop",
                status="running",
                message="An external simulator process holds the lock; stop it from its host terminal.",
            )
        return SimulateResponse(
            match_id=match_slug,
            action="stop",
            status="idle",
            message="No managed simulator is currently running for this match.",
        )

    async def shutdown(self) -> None:
        async with self._guard:
            entries = list(self._tasks.values())
            self._tasks.clear()
        for entry in entries:
            entry.stop_event.set()
        for entry in entries:
            entry.task.cancel()
        if entries:
            await asyncio.gather(
                *(entry.task for entry in entries),
                return_exceptions=True,
            )
