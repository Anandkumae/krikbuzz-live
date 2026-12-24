import asyncio
import time
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.match import Match
from app.services.scoring import persist_delivery
from app.services.scoring import score_innings
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.engine import Simulator, run_locked_loop
from app.simulator.lock import RedisLeaderLock
from app.simulator.teams import TEAM_A, TEAM_B


class ZeroRunRandom:
    def choices(self, population, weights=None, *, k=1):
        if weights is not None and len(weights) != len(population):
            raise ValueError("weights and population must have equal lengths")
        if population == ["normal", "wide", "no_ball", "bye", "leg_bye"]:
            selected = "normal"
        else:
            selected = 0
        return [selected for _ in range(k)]

    def random(self) -> float:
        return 1.0


@pytest.mark.asyncio
async def test_sequence_continues_across_innings_and_simulator_restart(
    db_session: AsyncSession,
) -> None:
    slug = f"restart-{uuid4()}"
    match = Match(
        slug=slug,
        name="Restart test",
        team_a=TEAM_A.name,
        team_b=TEAM_B.name,
        status="live",
        current_innings=1,
        current_cycle=1,
    )
    db_session.add(match)
    await db_session.flush()
    db_session.add(
        Innings(
            match_id=match.id,
            innings_number=1,
            cycle_number=1,
            batting_team=TEAM_A.name,
            bowling_team=TEAM_B.name,
            status="in_progress",
        )
    )
    await db_session.flush()
    first_simulator = Simulator(
        rng=ZeroRunRandom(),
        max_overs=1,
        match_slug=slug,
    )

    first_events = [
        await first_simulator.step(db_session)
        for _ in range(6)
    ]
    second_simulator = Simulator(
        rng=ZeroRunRandom(),
        max_overs=1,
        match_slug=slug,
    )
    next_event = await second_simulator.step(db_session)

    assert [event.seq for event in first_events] == [1, 2, 3, 4, 5, 6]
    assert first_events[-1].innings_number == 1
    assert next_event.seq == 7
    assert next_event.innings_number == 2
    assert next_event.cycle_number == 1
    assert match.last_ball_seq == 7
    count = await db_session.scalar(
        select(func.count()).select_from(Ball).where(Ball.match_id == match.id)
    )
    assert count == 7


@pytest.mark.asyncio
async def test_simulator_cycles_after_two_completed_innings(
    db_session: AsyncSession,
) -> None:
    slug = f"cycle-{uuid4()}"
    match = Match(
        slug=slug,
        name="Cycle test",
        team_a=TEAM_A.name,
        team_b=TEAM_B.name,
        status="live",
        current_innings=1,
        current_cycle=1,
    )
    db_session.add(match)
    await db_session.flush()
    db_session.add(
        Innings(
            match_id=match.id,
            innings_number=1,
            cycle_number=1,
            batting_team=TEAM_A.name,
            bowling_team=TEAM_B.name,
            status="in_progress",
        )
    )
    await db_session.flush()
    simulator = Simulator(rng=ZeroRunRandom(), max_overs=1, match_slug=slug)

    for _ in range(12):
        await simulator.step(db_session)

    next_innings = await db_session.scalar(
        select(Innings).where(
            Innings.match_id == match.id,
            Innings.cycle_number == 2,
            Innings.innings_number == 1,
        )
    )
    assert match.current_cycle == 2
    assert match.current_innings == 1
    assert next_innings is not None
    assert next_innings.status == "in_progress"
    assert match.last_ball_seq == 12


@pytest.mark.asyncio
async def test_concurrent_delivery_writes_allocate_distinct_sequences() -> None:
    slug = f"concurrent-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Concurrent sequence test",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                current_innings=1,
                current_cycle=1,
            )
            session.add(match)
            await session.flush()
            innings = Innings(
                match_id=match.id,
                innings_number=1,
                cycle_number=1,
                batting_team=TEAM_A.name,
                bowling_team=TEAM_B.name,
                status="in_progress",
            )
            session.add(innings)
            await session.flush()
            match_id = match.id
            innings_id = innings.id

    async def write_ball() -> int:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                innings = await session.get(Innings, innings_id)
                assert innings is not None
                ball = await persist_delivery(
                    session,
                    match_id=match_id,
                    innings=innings,
                    batter=TEAM_A.batters[0],
                    bowler=TEAM_B.bowlers[0],
                    outcome=DeliveryOutcome(0, 0, None, True, False, None, False),
                    legal_balls_before=0,
                )
                return ball.seq

    try:
        sequences = await asyncio.gather(write_ball(), write_ball())
        assert sorted(sequences) == [1, 2]
    finally:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    BallOutbox.__table__.delete().where(
                        BallOutbox.match_id == match_id
                    )
                )
                await session.execute(
                    Ball.__table__.delete().where(Ball.match_id == match_id)
                )
                await session.execute(
                    Innings.__table__.delete().where(Innings.match_id == match_id)
                )
                await session.execute(
                    Match.__table__.delete().where(Match.id == match_id)
                )
        await engine.dispose()


@pytest.mark.asyncio
async def test_over_run_rate_and_extras_are_derived_from_persisted_balls(
    db_session: AsyncSession,
) -> None:
    match = Match(
        name="Scoring test",
        team_a="A",
        team_b="B",
        current_innings=1,
    )
    db_session.add(match)
    await db_session.flush()
    innings = Innings(
        match_id=match.id,
        innings_number=1,
        cycle_number=1,
        batting_team="A",
        bowling_team="B",
        status="in_progress",
    )
    db_session.add(innings)
    await db_session.flush()
    deliveries = [
        (1, 1, 0, 1, None, True),
        (2, 1, 1, 2, "bye", True),
        (3, 0, 1, 1, "wide", False),
    ]
    legal_balls = 0
    for seq, batter_runs, extras, total_runs, extra_type, is_legal in deliveries:
        db_session.add(
            Ball(
                match_id=match.id,
                innings_id=innings.id,
                seq=seq,
                over_number=legal_balls // 6 + 1,
                ball_number=legal_balls % 6 + 1,
                batter="Batter",
                bowler="Bowler",
                batter_runs=batter_runs,
                extras=extras,
                total_runs=total_runs,
                extra_type=extra_type,
                is_legal=is_legal,
            )
        )
        if is_legal:
            legal_balls += 1
    await db_session.flush()

    score = await score_innings(db_session, innings)

    assert score.runs == 4
    assert score.legal_balls == 2
    assert score.overs == "0.2"
    assert score.run_rate == 12.0
    assert score.extras == 2
    assert score.extras_by_type == {"bye": 1, "wide": 1}
    assert score.current_over_runs == 4


@pytest.mark.asyncio
async def test_redis_lock_prevents_two_simulator_leaders() -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    key = f"krikbuzz:test:simulator:{uuid4()}"
    first = RedisLeaderLock(redis, key=key, ttl_seconds=6)
    second = RedisLeaderLock(redis, key=key, ttl_seconds=6)
    try:
        assert await first.acquire()
        assert not await second.acquire()
        await first.release()
        assert await second.acquire()
    finally:
        await first.release()
        await second.release()
        await redis.aclose()


@pytest.mark.asyncio
async def test_simulator_loop_continues_and_stops_cleanly() -> None:
    class FakeLock:
        async def acquire(self) -> bool:
            return True

        async def renew_until_stopped(
            self,
            stop_event: asyncio.Event,
            lost_event: asyncio.Event,
        ) -> None:
            await stop_event.wait()
            if lost_event.is_set():
                return

        async def release(self) -> None:
            return None

    stop_event = asyncio.Event()
    ticks: list[float] = []

    async def tick() -> None:
        ticks.append(time.monotonic())

    async def stop_after_three_seconds() -> None:
        await asyncio.sleep(3.1)
        stop_event.set()

    await asyncio.gather(
        run_locked_loop(
            stop_event,
            tick,
            FakeLock(),
            interval_seconds=settings.simulator_interval_seconds,
        ),
        stop_after_three_seconds(),
    )

    assert len(ticks) >= 2
    assert max(later - earlier for earlier, later in zip(ticks, ticks[1:])) <= 3
