import asyncio
import json
import time
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete
from websockets.exceptions import ConnectionClosed
from websockets.asyncio.client import connect

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.models.match import Match
from app.models.over_result import OverResult
from app.models.prediction import Prediction
from app.models.user import User
from app.routers import websockets as websocket_router
from app.services.matches import get_match_by_identifier
from app.services.predictions import create_prediction
from app.simulator.engine import Simulator
from app.simulator.teams import TEAM_A, TEAM_B

from app.tests.realtime_helpers import (
    current_high_water_mark,
    generate_ball,
    open_ready_socket,
    receive_ball,
    running_api,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")

async def test_one_client_receives_required_ball_contract() -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        websocket = await open_ready_socket(base_url, since=since)
        try:
            expected_seq = await generate_ball()
            event = await asyncio.wait_for(receive_ball(websocket), timeout=3)
        finally:
            await websocket.close()

    assert event["type"] == "ball"
    assert event["seq"] == expected_seq
    assert event["matchId"] == "demo"
    assert set(
        ("innings", "over", "ball", "runs", "wicket", "timestamp")
    ).issubset(event)
    parsed_timestamp = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
    assert parsed_timestamp.tzinfo == timezone.utc


async def test_reconnect_replays_all_missed_balls_in_order() -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        expected = [await generate_ball(), await generate_ball(), await generate_ball()]
        websocket = await connect(
            f"{base_url}/ws?matchId=demo&since={since}",
            open_timeout=10,
            close_timeout=1,
        )
        try:
            events = []
            while True:
                message = json.loads(await websocket.recv())
                if message["type"] == "ball":
                    events.append(message)
                elif message["type"] == "ready":
                    break
        finally:
            await websocket.close()

    assert [event["seq"] for event in events] == expected


async def test_live_delivery_remains_ordered_across_consecutive_balls() -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        websocket = await open_ready_socket(base_url, since=since)
        try:
            expected = [await generate_ball(), await generate_ball(), await generate_ball()]
            events = [
                await asyncio.wait_for(receive_ball(websocket), timeout=3)
                for _ in expected
            ]
        finally:
            await websocket.close()

    assert [event["seq"] for event in events] == expected


async def test_ball_generated_during_replay_is_buffered_then_delivered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        original_replay = websocket_router.replay_match_events
        generated_seq: int | None = None

        async def replay_with_concurrent_ball(*args, **kwargs):
            nonlocal generated_seq
            if generated_seq is None:
                generated_seq = await generate_ball()
                await asyncio.sleep(settings.websocket_catchup_seconds * 2)
            return await original_replay(*args, **kwargs)

        monkeypatch.setattr(
            websocket_router,
            "replay_match_events",
            replay_with_concurrent_ball,
        )
        websocket = await connect(
            f"{base_url}/ws?matchId=demo&since={since}",
            open_timeout=10,
            close_timeout=1,
        )
        try:
            replayed_during_handoff = []
            while True:
                message = json.loads(await asyncio.wait_for(websocket.recv(), timeout=3))
                if message["type"] == "ball":
                    replayed_during_handoff.append(message)
                elif message["type"] == "ready":
                    break
        finally:
            await websocket.close()

    assert generated_seq is not None
    assert [event["seq"] for event in replayed_during_handoff] == [generated_seq]


async def test_application_heartbeat_accepts_pong(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "websocket_heartbeat_seconds", 0.2)
    async with running_api() as base_url:
        websocket = await open_ready_socket(
            base_url,
            since=await current_high_water_mark(),
        )
        try:
            ping = json.loads(await asyncio.wait_for(websocket.recv(), timeout=1))
            assert ping["type"] == "ping"
            await websocket.send(json.dumps({"type": "pong"}))
            expected_seq = await generate_ball()
            event = await asyncio.wait_for(receive_ball(websocket), timeout=2)
        finally:
            await websocket.close()

    assert event["seq"] == expected_seq


async def test_application_heartbeat_closes_client_without_pong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "websocket_heartbeat_seconds", 0.2)
    async with running_api() as base_url:
        websocket = await open_ready_socket(
            base_url,
            since=await current_high_water_mark(),
        )
        try:
            ping = json.loads(await asyncio.wait_for(websocket.recv(), timeout=1))
            assert ping["type"] == "ping"
            with pytest.raises(ConnectionClosed) as closed:
                while True:
                    await asyncio.wait_for(websocket.recv(), timeout=2)
        finally:
            await websocket.close()

    assert closed.value.rcvd is not None
    assert closed.value.rcvd.code == 1001


async def test_duplicate_pubsub_signal_is_not_delivered_twice() -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        websocket = await open_ready_socket(base_url, since=since)
        try:
            seq = await generate_ball()
            first = await asyncio.wait_for(receive_ball(websocket), timeout=3)
            connection_manager = websocket_router_connection_manager()
            await connection_manager.publish_sequence("demo", seq)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(receive_ball(websocket), timeout=0.15)
        finally:
            await websocket.close()

    assert first["seq"] == seq


def websocket_router_connection_manager():
    return websocket_router_app_state().connection_manager


def websocket_router_app_state():
    return app.state


async def test_multiple_clients_receive_only_their_match_events() -> None:
    slug = f"isolation-{uuid4()}"
    async with running_api() as base_url:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                match = Match(
                    slug=slug,
                    name="Isolation test",
                    team_a=TEAM_A.name,
                    team_b=TEAM_B.name,
                    status="live",
                    current_innings=1,
                    current_cycle=1,
                )
                session.add(match)
        demo_since = await current_high_water_mark("demo")
        other_since = await current_high_water_mark(slug)
        clients = await asyncio.gather(
            *(
                open_ready_socket(base_url, since=demo_since)
                for _ in range(3)
            ),
            open_ready_socket(
                base_url,
                match_identifier=slug,
                since=other_since,
            ),
        )
        try:
            demo_seq = await generate_ball()
            demo_events = await asyncio.gather(
                *(asyncio.wait_for(receive_ball(client), timeout=3) for client in clients[:3])
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(receive_ball(clients[3]), timeout=0.2)
        finally:
            await asyncio.gather(*(client.close() for client in clients))
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    match = await get_match_by_identifier(session, slug)
                    if match is not None:
                        await session.execute(
                            delete(BallOutbox).where(BallOutbox.match_id == match.id)
                        )
                        await session.execute(
                            delete(Ball).where(Ball.match_id == match.id)
                        )
                        await session.execute(
                            delete(Innings).where(Innings.match_id == match.id)
                        )
                        await session.execute(
                            delete(Match).where(Match.id == match.id)
                        )

    assert all(event["seq"] == demo_seq for event in demo_events)
    assert all(event["matchId"] == "demo" for event in demo_events)


async def test_fifty_clients_receive_live_ball_within_one_second() -> None:
    async with running_api() as base_url:
        since = await current_high_water_mark()
        clients = await asyncio.gather(
            *(open_ready_socket(base_url, since=since) for _ in range(50))
        )
        try:
            started = time.perf_counter()
            expected_seq = await generate_ball()
            events = await asyncio.wait_for(
                asyncio.gather(*(receive_ball(client) for client in clients)),
                timeout=5,
            )
            latency_seconds = time.perf_counter() - started
        finally:
            await asyncio.gather(*(client.close() for client in clients))

    assert all(event["seq"] == expected_seq for event in events)
    assert latency_seconds < 1.0
    print(
        f"50-client ball delivery latency: {latency_seconds * 1000:.2f} ms "
        f"(all clients received seq {expected_seq})"
    )


async def test_buffer_overflow_closes_for_safe_reconnect() -> None:
    async with running_api() as base_url:
        manager = websocket_router_app_state().connection_manager
        original_queue_size = manager.queue_size
        manager.queue_size = 1
        since = await current_high_water_mark()
        websocket = await open_ready_socket(base_url, since=since)
        try:
            await manager.publish_sequence("demo", since + 1)
            await manager.publish_sequence("demo", since + 2)
            with pytest.raises(ConnectionClosed) as closed:
                await asyncio.wait_for(websocket.recv(), timeout=3)
        finally:
            await websocket.close()
            manager.queue_size = original_queue_size
        reconnected = await open_ready_socket(base_url, since=since)
        await reconnected.close()

    assert closed.value.rcvd.code == 1013


async def test_disconnected_client_is_removed_from_manager() -> None:
    async with running_api() as base_url:
        websocket = await open_ready_socket(
            base_url,
            since=await current_high_water_mark(),
        )
        manager = websocket_router_app_state().connection_manager
        await websocket.close()
        for _ in range(50):
            if not await manager.active_matches():
                break
            await asyncio.sleep(0.01)

    assert await manager.active_matches() == {}


class ZeroRunRandom:
    def choices(self, population, weights=None, *, k=1):
        if weights is not None and len(weights) != len(population):
            raise ValueError("weights and population must have equal lengths")
        selected = "normal" if population[0] == "normal" else 0
        return [selected for _ in range(k)]

    def random(self) -> float:
        return 1.0


async def test_scored_prediction_publishes_live_leaderboard_update() -> None:
    slug = f"leaderboard-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Leaderboard realtime test",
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
                name="Live fan",
            )
            session.add_all((innings, fan))
            await session.flush()
            await create_prediction(
                session,
                match_identifier=slug,
                user=fan,
                innings_number=1,
                over_number=1,
                bucket="0-5",
            )
            match_id = match.id
            fan_id = fan.id

    async def receive_leaderboard(websocket) -> dict:
        while True:
            message = json.loads(await websocket.recv())
            if message["type"] == "ping":
                await websocket.send(json.dumps({"type": "pong"}))
            elif message["type"] == "leaderboard":
                return message

    async with running_api() as base_url:
        websocket = await open_ready_socket(base_url, match_identifier=slug)
        try:
            simulator = Simulator(
                rng=ZeroRunRandom(),
                max_overs=1,
                match_slug=slug,
            )
            for _ in range(6):
                await simulator.tick_once()
            event = await asyncio.wait_for(
                receive_leaderboard(websocket),
                timeout=3,
            )
        finally:
            await websocket.close()
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    await session.execute(
                        delete(LeaderboardOutbox).where(
                            LeaderboardOutbox.match_id == match_id
                        )
                    )
                    await session.execute(
                        delete(BallOutbox).where(BallOutbox.match_id == match_id)
                    )
                    await session.execute(
                        delete(OverResult).where(
                            OverResult.match_id == match_id
                        )
                    )
                    await session.execute(
                        delete(Prediction).where(Prediction.match_id == match_id)
                    )
                    await session.execute(
                        delete(Ball).where(Ball.match_id == match_id)
                    )
                    await session.execute(
                        delete(Innings).where(Innings.match_id == match_id)
                    )
                    await session.execute(delete(User).where(User.id == fan_id))
                    await session.execute(
                        delete(Match).where(Match.id == match_id)
                    )

    assert event["type"] == "leaderboard"
    assert event["matchId"] == slug
    assert event["leaderboard"][0]["display_name"] == "Live fan"
    assert event["leaderboard"][0]["total_points"] == 10
    assert event["leaderboard"][0]["rank"] == 1
