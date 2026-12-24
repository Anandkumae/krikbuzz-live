import asyncio
import logging
import random
import signal
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.innings import Innings
from app.models.match import Match
from app.schemas.ball import BallBroadcast
from app.services.matches import DEMO_MATCH_SLUG, ensure_demo_match, ensure_active_innings
from app.services.scoring import ball_event, persist_delivery, score_innings
from app.simulator.delivery_engine import DeliveryOutcome, RandomSource, generate_delivery
from app.simulator.lock import (
    RedisLeaderLock,
    LeaderLock,
    SimulatorAlreadyRunningError,
    SimulatorLockLostError,
)
from app.simulator.teams import TEAMS

logger = logging.getLogger("krikbuzz.simulator")
BALL_CHANNEL = "krikbuzz:matches:{match_slug}:balls"


class BallPublisher(Protocol):
    async def publish(self, event: BallBroadcast) -> None: ...


class RedisBallPublisher:
    def __init__(self, redis: Redis, *, match_slug: str = DEMO_MATCH_SLUG) -> None:
        self.redis = redis
        self.channel = BALL_CHANNEL.format(match_slug=match_slug)

    async def publish(self, event: BallBroadcast) -> None:
        await self.redis.publish(self.channel, event.model_dump_json())


class Simulator:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
        publisher: BallPublisher | None = None,
        rng: RandomSource | None = None,
        max_overs: int | None = None,
        match_slug: str = DEMO_MATCH_SLUG,
    ) -> None:
        self.session_factory = session_factory
        self.publisher = publisher
        self.rng = rng or random.Random()
        self.max_overs = (
            settings.simulator_max_overs if max_overs is None else max_overs
        )
        self.match_slug = match_slug

    async def initialize(self) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                await ensure_demo_match(session)

    async def step(self, session: AsyncSession) -> BallBroadcast:
        match = await session.scalar(
            select(Match)
            .where(Match.slug == self.match_slug)
            .with_for_update()
        )
        if match is None:
            if self.match_slug != DEMO_MATCH_SLUG:
                raise LookupError(f"Simulator match {self.match_slug!r} does not exist")
            match = await ensure_demo_match(session)

        innings = await ensure_active_innings(session, match)
        score_before = await score_innings(session, innings)
        batting_roster = TEAMS[innings.batting_team].batters
        bowling_roster = TEAMS[innings.bowling_team].bowlers
        batter = batting_roster[innings.striker_index]
        bowler_index = (score_before.legal_balls // 6) % len(bowling_roster)
        bowler = bowling_roster[bowler_index]
        outcome = generate_delivery(self.rng)

        ball = await persist_delivery(
            session,
            match_id=match.id,
            innings=innings,
            batter=batter,
            bowler=bowler,
            outcome=outcome,
            legal_balls_before=score_before.legal_balls,
        )
        self._advance_batting_state(innings, outcome, ball.ball_number)
        await session.flush()

        score_after = await score_innings(session, innings)
        innings_complete = (
            score_after.wickets >= 10
            or score_after.legal_balls >= self.max_overs * 6
        )
        if innings.innings_number == 2:
            first_innings = await session.scalar(
                select(Innings).where(
                    Innings.match_id == match.id,
                    Innings.cycle_number == innings.cycle_number,
                    Innings.innings_number == 1,
                )
            )
            if first_innings is not None:
                first_score = await score_innings(session, first_innings)
                innings_complete = innings_complete or score_after.runs > first_score.runs

        if innings_complete:
            innings.status = "completed"
            await session.flush()
            score_after = await score_innings(session, innings)
            if innings.innings_number == 1:
                match.current_innings = 2
            else:
                match.current_cycle += 1
                match.current_innings = 1
            await ensure_active_innings(session, match)

        event = ball_event(ball, innings)
        return BallBroadcast(**event.model_dump(), score=score_after)

    async def tick_once(self) -> BallBroadcast:
        async with self.session_factory() as session:
            async with session.begin():
                event = await self.step(session)
        if self.publisher is not None:
            await self.publisher.publish(event)
        return event

    @staticmethod
    def _advance_batting_state(
        innings: Innings,
        outcome: DeliveryOutcome,
        ball_number: int,
    ) -> None:
        if outcome.is_wicket:
            innings.striker_index = innings.next_batter_index
            innings.next_batter_index += 1
        if outcome.strike_changed:
            innings.striker_index, innings.non_striker_index = (
                innings.non_striker_index,
                innings.striker_index,
            )
        if outcome.is_legal and ball_number == 6:
            innings.striker_index, innings.non_striker_index = (
                innings.non_striker_index,
                innings.striker_index,
            )


async def run_locked_loop(
    stop_event: asyncio.Event,
    tick: Callable[[], Awaitable[object]],
    lock: LeaderLock,
    *,
    interval_seconds: float,
) -> None:
    if not await lock.acquire():
        raise SimulatorAlreadyRunningError("Another simulator instance holds the Redis lock")

    lost_event = asyncio.Event()
    renewal_task = asyncio.create_task(lock.renew_until_stopped(stop_event, lost_event))
    try:
        while not stop_event.is_set():
            if lost_event.is_set():
                raise SimulatorLockLostError("Simulator stopped after losing its Redis lock")
            started_at = time.monotonic()
            try:
                await tick()
            except Exception:
                logger.exception("Simulator tick failed; retrying on the next interval")
            if lost_event.is_set():
                raise SimulatorLockLostError("Simulator stopped after losing its Redis lock")
            remaining = max(0.0, interval_seconds - (time.monotonic() - started_at))
            if remaining:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=remaining)
                except TimeoutError:
                    pass
    finally:
        stop_event.set()
        renewal_task.cancel()
        try:
            await renewal_task
        except asyncio.CancelledError:
            pass
        await lock.release()


async def run_simulator(stop_event: asyncio.Event) -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    lock = RedisLeaderLock(
        redis,
        key=f"krikbuzz:simulator:{DEMO_MATCH_SLUG}:leader",
        ttl_seconds=settings.simulator_lock_ttl_seconds,
    )
    simulator = Simulator(publisher=RedisBallPublisher(redis))
    try:
        await redis.ping()
        await simulator.initialize()
        await run_locked_loop(
            stop_event,
            simulator.tick_once,
            lock,
            interval_seconds=settings.simulator_interval_seconds,
        )
    finally:
        await redis.aclose()


async def main() -> int:
    stop_event = asyncio.Event()
    for signal_name in ("SIGINT", "SIGTERM"):
        signal_value = getattr(signal, signal_name, None)
        if signal_value is not None:
            signal.signal(signal_value, lambda *_: stop_event.set())

    try:
        await run_simulator(stop_event)
    except SimulatorAlreadyRunningError as error:
        logger.error("%s", error)
        return 1
    except SimulatorLockLostError:
        logger.exception("Simulator exited because its distributed lock was lost")
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    raise SystemExit(asyncio.run(main()))
