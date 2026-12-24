import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from fastapi import WebSocket
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.models.match import Match
from app.models.over_result import OverResult
from app.models.prediction import Prediction
from app.models.user import User
from app.realtime.manager import ConnectionManager
from app.realtime.redis_transport import (
    LEADERBOARD_CHANNEL,
    MATCH_CHANNEL,
    BallOutboxRelay,
    LeaderboardOutboxRelay,
    PubSub,
    RedisEventSubscriber,
)
from app.schemas.realtime import RealtimeBallEvent
from app.schemas.realtime import RealtimeLeaderboardEvent
from app.schemas.leaderboard import LeaderboardEntry
from app.services.predictions import settle_over
from app.services.scoring import persist_delivery
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.teams import TEAM_A, TEAM_B
from app.tests.realtime_helpers import generate_ball

pytestmark = pytest.mark.asyncio(loop_scope="module")

def stub_websocket() -> WebSocket:
    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: dict[str, Any]) -> None:
        if message.get("type") != "websocket.send":
            raise ValueError("unexpected ASGI WebSocket output")
        return None

    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "scheme": "ws",
        "path": "/ws",
        "raw_path": b"/ws",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8000),
        "subprotocols": [],
    }
    return WebSocket(scope, receive, send)


class FailingPubSub:
    def __init__(self, owner: "FailingSubscriptionClient") -> None:
        self.owner = owner

    async def psubscribe(self, *patterns: str) -> object:
        self.owner.attempts += 1
        if not patterns:
            raise ValueError("at least one Pub/Sub pattern is required")
        raise RedisError("injected subscribe failure")

    async def listen(self) -> AsyncIterator[dict[str, Any]]:
        await asyncio.Event().wait()
        yield {}

    async def aclose(self) -> None:
        return None


class FailingSubscriptionClient:
    def __init__(self) -> None:
        self.attempts = 0

    def pubsub(self) -> PubSub:
        return FailingPubSub(self)


class FailingPublisher:
    async def publish(self, channel: str, message: str) -> object:
        if not channel or not message:
            raise ValueError("channel and message are required")
        raise RedisError("injected publish failure")


class RecordingPublisher:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def publish(self, channel: str, message: str) -> object:
        self.messages.append((channel, message))
        return 1


class NoopLeaderLock:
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


async def test_subscriber_retries_after_redis_subscription_failure() -> None:
    redis = FailingSubscriptionClient()
    subscriber = RedisEventSubscriber(
        redis,
        ConnectionManager(),
        reconnect_seconds=0.01,
    )
    stop_event = asyncio.Event()
    task = asyncio.create_task(subscriber.run_forever(stop_event))
    try:
        for _ in range(100):
            if redis.attempts >= 3:
                break
            await asyncio.sleep(0.005)
    finally:
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

    assert redis.attempts >= 3


async def test_failed_redis_publish_keeps_outbox_pending_until_retry() -> None:
    seq = await generate_ball()
    relay = BallOutboxRelay(
        FailingPublisher(),
        AsyncSessionLocal,
        lock=NoopLeaderLock(),
    )

    with pytest.raises(RedisError, match="injected publish failure"):
        await relay.publish_one()

    async with AsyncSessionLocal() as session:
        match = await session.scalar(select(Match).where(Match.slug == "demo"))
        assert match is not None
        outbox_event = await session.scalar(
            select(BallOutbox).where(
                BallOutbox.match_id == match.id,
                BallOutbox.seq == seq,
            )
        )
    assert outbox_event is not None
    assert outbox_event.published_at is None

    recovered_publisher = RecordingPublisher()
    retry_relay = BallOutboxRelay(
        recovered_publisher,
        AsyncSessionLocal,
        lock=NoopLeaderLock(),
    )
    assert await retry_relay.publish_one()

    async with AsyncSessionLocal() as session:
        match = await session.scalar(select(Match).where(Match.slug == "demo"))
        assert match is not None
        outbox_event = await session.scalar(
            select(BallOutbox).where(
                BallOutbox.match_id == match.id,
                BallOutbox.seq == seq,
            )
        )
    assert outbox_event is not None
    assert outbox_event.published_at is not None
    assert recovered_publisher.messages[0][0] == "match:demo:balls"


async def test_two_independent_hubs_receive_redis_pubsub_event() -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    managers = [ConnectionManager(), ConnectionManager()]
    clients = []
    stop_events = [asyncio.Event(), asyncio.Event()]
    tasks: list[asyncio.Task[None]] = []
    try:
        async with AsyncSessionLocal() as session:
            match = await session.scalar(select(Match).where(Match.slug == "demo"))
            assert match is not None
            match_id = match.id
        for manager in managers:
            client = await manager.register(
                stub_websocket(),
                match_identifier="demo",
                match_id=match_id,
                since=0,
            )
            client.set_high_water_mark(0)
            client.replaying = False
            clients.append(client)
        for index, manager in enumerate(managers):
            subscriber = RedisEventSubscriber(
                redis,
                manager,
                reconnect_seconds=0.01,
            )
            tasks.append(asyncio.create_task(subscriber.run_forever(stop_events[index])))

        await asyncio.sleep(0.1)
        event = RealtimeBallEvent(
            seq=1,
            match_id="demo",
            innings=1,
            over=1,
            ball=1,
            runs=4,
            wicket=False,
            timestamp=datetime.now(timezone.utc),
        )
        await redis.publish(
            MATCH_CHANNEL.format(match_identifier="demo"),
            event.model_dump_json(by_alias=True),
        )
        received = await asyncio.gather(
            *(asyncio.wait_for(client.queue.get(), timeout=2) for client in clients)
        )
    finally:
        for stop_event in stop_events:
            stop_event.set()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for manager, client in zip(managers, clients):
            await manager.unregister(client)
        await redis.aclose()

    assert received == [1, 1]
    await engine.dispose()


async def test_two_independent_hubs_receive_leaderboard_event() -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    managers = [ConnectionManager(), ConnectionManager()]
    clients = []
    stop_events = [asyncio.Event(), asyncio.Event()]
    tasks: list[asyncio.Task[None]] = []
    try:
        async with AsyncSessionLocal() as session:
            match = await session.scalar(select(Match).where(Match.slug == "demo"))
            assert match is not None
            match_id = match.id
        for manager in managers:
            client = await manager.register(
                stub_websocket(),
                match_identifier="demo",
                match_id=match_id,
                since=0,
            )
            client.replaying = False
            clients.append(client)
        for index, manager in enumerate(managers):
            subscriber = RedisEventSubscriber(
                redis,
                manager,
                reconnect_seconds=0.01,
            )
            tasks.append(asyncio.create_task(subscriber.run_forever(stop_events[index])))

        await asyncio.sleep(0.1)
        event = RealtimeLeaderboardEvent(
            event_id=uuid4(),
            match_id="demo",
            seq=1,
            leaderboard=[
                LeaderboardEntry(
                    rank=1,
                    user_id=uuid4(),
                    display_name="Fan",
                    total_points=10,
                    correct_predictions=1,
                    total_predictions=1,
                )
            ],
        )
        await redis.publish(
            LEADERBOARD_CHANNEL.format(match_identifier="demo"),
            event.model_dump_json(by_alias=True),
        )
        received = await asyncio.gather(
            *(
                asyncio.wait_for(client.leaderboard_queue.get(), timeout=2)
                for client in clients
            )
        )
    finally:
        for stop_event in stop_events:
            stop_event.set()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for manager, client in zip(managers, clients):
            await manager.unregister(client)
        await redis.aclose()

    assert received == [event, event]
    await engine.dispose()


async def test_failed_leaderboard_publish_keeps_outbox_pending_until_retry() -> None:
    slug = f"leaderboard-outbox-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Leaderboard outbox test",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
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
            fan = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Outbox fan",
            )
            session.add_all((innings, fan))
            await session.flush()
            fan_id = fan.id
            session.add(
                Prediction(
                    user_id=fan.id,
                    match_id=match.id,
                    innings_id=innings.id,
                    over_number=1,
                    bucket="0-5",
                )
            )
            await session.flush()
            for ball_index in range(6):
                await persist_delivery(
                    session,
                    match_id=match.id,
                    innings=innings,
                    batter=TEAM_A.batters[0],
                    bowler=TEAM_B.bowlers[0],
                    outcome=DeliveryOutcome(0, 0, None, True, False, None, False),
                    legal_balls_before=ball_index,
                )
            await settle_over(session, innings=innings, over_number=1)
            match_id = match.id

    try:
        relay = LeaderboardOutboxRelay(
            FailingPublisher(),
            AsyncSessionLocal,
            lock=NoopLeaderLock(),
        )
        with pytest.raises(RedisError, match="injected publish failure"):
            await relay.publish_one()

        async with AsyncSessionLocal() as session:
            outbox_event = await session.scalar(
                select(LeaderboardOutbox).where(
                    LeaderboardOutbox.match_id == match_id
                )
            )
        assert outbox_event is not None
        assert outbox_event.published_at is None

        recovered_publisher = RecordingPublisher()
        retry_relay = LeaderboardOutboxRelay(
            recovered_publisher,
            AsyncSessionLocal,
            lock=NoopLeaderLock(),
        )
        assert await retry_relay.publish_one()
        async with AsyncSessionLocal() as session:
            outbox_event = await session.scalar(
                select(LeaderboardOutbox).where(
                    LeaderboardOutbox.match_id == match_id
                )
            )
        assert outbox_event is not None
        assert outbox_event.published_at is not None
        assert recovered_publisher.messages[0][0] == LEADERBOARD_CHANNEL.format(
            match_identifier=slug
        )
    finally:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    delete(LeaderboardOutbox).where(
                        LeaderboardOutbox.match_id == match_id
                    )
                )
                await session.execute(
                    delete(OverResult).where(OverResult.match_id == match_id)
                )
                await session.execute(
                    delete(BallOutbox).where(BallOutbox.match_id == match_id)
                )
                await session.execute(
                    delete(Prediction).where(Prediction.match_id == match_id)
                )
                await session.execute(delete(Ball).where(Ball.match_id == match_id))
                await session.execute(
                    delete(Innings).where(Innings.match_id == match_id)
                )
                match = await session.scalar(
                    select(Match).where(Match.id == match_id)
                )
                if match is not None:
                    await session.execute(
                        delete(User).where(User.id == fan_id)
                    )
                    await session.execute(delete(Match).where(Match.id == match_id))
        await engine.dispose()
