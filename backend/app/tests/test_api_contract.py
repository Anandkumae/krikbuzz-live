import asyncio
import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import delete

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.core.security import create_access_token
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.chat_message import ChatMessage
from app.models.innings import Innings
from app.models.match import Match
from app.models.prediction import Prediction
from app.models.user import User
from app.services.ai.base_provider import AIProvider, AIResponse
from app.services.ai.match_qa_service import MatchQAService
from app.services.ai.moderation_service import ChatRateLimiter, ModerationService
from app.services.scoring import persist_delivery
from app.services.simulator_control import SimulatorControlService, simulator_lock_key
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.lock import RedisLeaderLock
from app.simulator.teams import TEAM_A, TEAM_B
from app.tests.realtime_helpers import open_ready_socket, running_api


class StaticAllowModerationProvider(AIProvider):
    @property
    def provider_name(self) -> str:
        return "mock-mod"

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_output_tokens: int = 150,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        return AIResponse(
            text=json.dumps({"allowed": True, "categories": [], "reason": "Safe"}),
            model="mock",
            provider="mock-mod",
        )


class StaticQAProvider(AIProvider):
    @property
    def provider_name(self) -> str:
        return "mock-qa"

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_output_tokens: int = 200,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        return AIResponse(
            text="Virat is the top scorer with 4 runs.",
            model="mock",
            provider="mock-qa",
        )


async def _cleanup_match(match_id) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(ChatMessage).where(ChatMessage.match_id == match_id)
            )
            await session.execute(
                delete(Prediction).where(Prediction.match_id == match_id)
            )
            await session.execute(
                delete(BallOutbox).where(BallOutbox.match_id == match_id)
            )
            await session.execute(delete(Ball).where(Ball.match_id == match_id))
            await session.execute(delete(Innings).where(Innings.match_id == match_id))
            await session.execute(delete(Match).where(Match.id == match_id))


async def _cleanup_users(*user_ids) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            for user_id in user_ids:
                await session.execute(delete(User).where(User.id == user_id))


def test_openapi_exposes_all_required_rest_endpoints() -> None:
    schema = app.openapi()
    paths = schema["paths"]

    required = [
        ("get", "/api/health"),
        ("post", "/api/auth/signup"),
        ("post", "/api/auth/login"),
        ("get", "/api/matches"),
        ("get", "/api/matches/{match_identifier}/balls"),
        ("post", "/api/matches/{match_identifier}/predictions"),
        ("get", "/api/matches/{match_identifier}/leaderboard"),
        ("post", "/api/matches/{match_identifier}/chat"),
        ("post", "/api/matches/{match_identifier}/ask"),
        ("post", "/api/matches/{match_identifier}/simulate"),
    ]
    for method, path in required:
        assert path in paths, f"Missing OpenAPI path: {path}"
        assert method in paths[path], f"Missing method {method.upper()} on {path}"


@pytest.mark.asyncio
async def test_balls_endpoint_pagination_has_no_gaps_or_duplicates() -> None:
    slug = f"paginate-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Pagination match",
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
            session.add(innings)
            await session.flush()
            expected_seqs: list[int] = []
            for idx in range(5):
                ball = await persist_delivery(
                    session,
                    match_id=match.id,
                    innings=innings,
                    batter="Batter A",
                    bowler="Bowler B",
                    outcome=DeliveryOutcome(1, 0, None, True, False, None, True),
                    legal_balls_before=idx,
                )
                expected_seqs.append(ball.seq)
            match_id = match.id

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            collected: list[int] = []
            since = 0
            while True:
                resp = await client.get(
                    f"/api/matches/{slug}/balls",
                    params={"since": since, "limit": 2},
                )
                assert resp.status_code == 200
                body = resp.json()
                assert set(body.keys()) == {"balls"}
                page = body["balls"]
                if not page:
                    break
                seqs = [b["seq"] for b in page]
                assert all(seq > since for seq in seqs)
                assert seqs == sorted(seqs)
                collected.extend(seqs)
                since = seqs[-1]

            assert collected == expected_seqs
            assert len(collected) == len(set(collected))

            missing = await client.get(f"/api/matches/missing-{uuid4()}/balls")
            assert missing.status_code == 404
    finally:
        await _cleanup_match(match_id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_chat_sanitization_redis_rate_limit_and_match_isolation() -> None:
    slug_a = f"chat-a-{uuid4()}"
    slug_b = f"chat-b-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match_a = Match(
                slug=slug_a,
                name="Chat Match A",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            match_b = Match(
                slug=slug_b,
                name="Chat Match B",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            user = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Contract Fan",
                role="fan",
            )
            session.add_all((match_a, match_b, user))
            await session.flush()
            match_a_id, match_b_id, user_id = match_a.id, match_b.id, user.id
            token = create_access_token(user)

    headers = {"Authorization": f"Bearer {token}"}
    async with running_api() as base_url:
        app.state.moderation_service = ModerationService(
            StaticAllowModerationProvider()
        )
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        await redis.delete(f"krikbuzz:chat:ratelimit:{user_id}")
        app.state.chat_rate_limiter = ChatRateLimiter(
            redis=redis,
            max_messages=5,
            window_seconds=10,
        )
        sock_a = await open_ready_socket(base_url, match_identifier=slug_a)
        sock_b = await open_ready_socket(base_url, match_identifier=slug_b)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                # HTML tag-only message rejected after sanitization
                bad = await client.post(
                    f"/api/matches/{slug_a}/chat",
                    json={"text": "<script></script>   "},
                    headers=headers,
                )
                assert bad.status_code == 422

                # Safe text with script tags stripped
                resp = await client.post(
                    f"/api/matches/{slug_a}/chat",
                    json={"text": "<b>Great shot!</b>\x00"},
                    headers=headers,
                )
                assert resp.status_code == 201
                assert resp.json()["text"] == "Great shot!"

                # Verify exact WebSocket chat event structure and match isolation
                async def _recv_chat(ws):
                    while True:
                        frame = json.loads(await ws.recv())
                        if frame.get("type") == "ping":
                            await ws.send(json.dumps({"type": "pong"}))
                        elif frame.get("type") == "chat":
                            return frame

                chat_event = await asyncio.wait_for(_recv_chat(sock_a), timeout=3)
                assert set(chat_event.keys()) == {"type", "message"}
                assert chat_event["type"] == "chat"
                msg = chat_event["message"]
                assert set(msg.keys()) == {
                    "id",
                    "user_id",
                    "name",
                    "text",
                    "created_at",
                }
                assert msg["user_id"] == str(user_id)
                assert msg["name"] == "Contract Fan"
                assert msg["text"] == "Great shot!"

                # Match B must NOT receive Match A's chat message
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(_recv_chat(sock_b), timeout=0.25)

                # Distributed Redis rolling rate limit: 4 more allowed (total 5), 6th -> 429
                for i in range(4):
                    ok = await client.post(
                        f"/api/matches/{slug_a}/chat",
                        json={"text": f"Msg {i + 2}"},
                        headers=headers,
                    )
                    assert ok.status_code == 201

                rate_limited = await client.post(
                    f"/api/matches/{slug_a}/chat",
                    json={"text": "Msg 6"},
                    headers=headers,
                )
                assert rate_limited.status_code == 429
        finally:
            await sock_a.close()
            await sock_b.close()
            await redis.delete(f"krikbuzz:chat:ratelimit:{user_id}")
            await redis.aclose()
            await _cleanup_match(match_a_id)
            await _cleanup_match(match_b_id)
            await _cleanup_users(user_id)


@pytest.mark.asyncio
async def test_admin_simulator_endpoint_security_and_duplicate_prevention() -> None:
    slug = f"sim-ctrl-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Simulator Control Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            fan = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Regular Fan",
                role="fan",
            )
            admin = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Match Admin",
                role="admin",
            )
            session.add_all((match, fan, admin))
            await session.flush()
            match_id, fan_id, admin_id = match.id, fan.id, admin.id
            fan_token = create_access_token(fan)
            admin_token = create_access_token(admin)

    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    control = SimulatorControlService(redis, session_factory=AsyncSessionLocal)
    app.state.redis = redis
    app.state.simulator_control = control
    external_lock = RedisLeaderLock(
        redis,
        key=simulator_lock_key(slug),
        ttl_seconds=15,
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            # Unauthenticated -> 401
            assert (
                await client.post(f"/api/matches/{slug}/simulate")
            ).status_code == 401

            # Fan -> 403
            assert (
                await client.post(
                    f"/api/matches/{slug}/simulate",
                    headers={"Authorization": f"Bearer {fan_token}"},
                )
            ).status_code == 403

            admin_headers = {"Authorization": f"Bearer {admin_token}"}

            # Unknown match -> 404
            assert (
                await client.post(
                    f"/api/matches/missing-{uuid4()}/simulate",
                    headers=admin_headers,
                )
            ).status_code == 404

            # Arbitrary seq field rejected -> 422
            assert (
                await client.post(
                    f"/api/matches/{slug}/simulate",
                    json={"seq": 999},
                    headers=admin_headers,
                )
            ).status_code == 422

            # Safe step succeeds with server-assigned seq
            step_resp = await client.post(
                f"/api/matches/{slug}/simulate",
                headers=admin_headers,
            )
            assert step_resp.status_code == 200
            step_body = step_resp.json()
            assert step_body["match_id"] == slug
            assert step_body["action"] == "step"
            assert step_body["status"] == "completed"
            assert step_body["seq"] == 1
            assert step_body["ball"]["seq"] == 1

            # Duplicate simulator prevented with 409 when Redis lock is held
            assert await external_lock.acquire()
            try:
                conflict = await client.post(
                    f"/api/matches/{slug}/simulate",
                    json={"action": "step"},
                    headers=admin_headers,
                )
                assert conflict.status_code == 409

                conflict_start = await client.post(
                    f"/api/matches/{slug}/simulate",
                    json={"action": "start"},
                    headers=admin_headers,
                )
                assert conflict_start.status_code == 409

                status_resp = await client.post(
                    f"/api/matches/{slug}/simulate",
                    json={"action": "status"},
                    headers=admin_headers,
                )
                assert status_resp.status_code == 200
                assert status_resp.json()["status"] == "running"
            finally:
                await external_lock.release()
    finally:
        await control.shutdown()
        await redis.aclose()
        await _cleanup_match(match_id)
        await _cleanup_users(fan_id, admin_id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_ask_endpoint_contract_response_shape() -> None:
    slug = f"ask-contract-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Ask Contract Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            user = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Ask Fan",
                role="fan",
            )
            session.add_all((match, user))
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
            await persist_delivery(
                session,
                match_id=match.id,
                innings=innings,
                batter="Virat",
                bowler="Bowler",
                outcome=DeliveryOutcome(4, 0, None, True, False, None, False),
                legal_balls_before=0,
            )
            match_id, user_id = match.id, user.id
            token = create_access_token(user)

    app.state.match_qa_service = MatchQAService(StaticQAProvider())
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            unauth = await client.post(
                f"/api/matches/{slug}/ask",
                json={"question": "Who is the top scorer?"},
            )
            assert unauth.status_code == 401

            resp = await client.post(
                f"/api/matches/{slug}/ask",
                json={"question": "Who is the top scorer?"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 200
            assert resp.json() == {"answer": "Virat is the top scorer with 4 runs."}
            assert isinstance(resp.json()["answer"], str)
    finally:
        await _cleanup_match(match_id)
        await _cleanup_users(user_id)
        await engine.dispose()
