import asyncio
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.chat_message import ChatMessage
from app.models.commentary_job import CommentaryJob
from app.models.innings import Innings
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.models.match import Match
from app.models.over_result import OverResult
from app.models.prediction import Prediction
from app.models.user import User
from app.realtime.manager import ConnectionManager
from app.schemas.chat_message import ChatMessageEventPayload
from app.schemas.realtime import RealtimeChatEvent, RealtimeCommentaryEvent
from app.services.ai.base_provider import AIProvider, AIProviderError, AIResponse
from app.services.ai.commentary_service import CommentaryService, CommentaryWorker
from app.services.ai.match_qa_service import MatchQAService
from app.services.ai.moderation_service import ChatRateLimiter, ModerationService
from app.simulator.engine import Simulator
from app.simulator.teams import TEAM_A, TEAM_B
from app.tests.realtime_helpers import open_ready_socket, receive_ball, running_api


class ScriptedE2EAIProvider(AIProvider):
    """Mock AI provider handling commentary, moderation, and Ask the Match."""

    @property
    def provider_name(self) -> str:
        return "mock-e2e"

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = 256,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        if json_mode:
            payload = json.loads(user_prompt.split("\n", 1)[1])
            msg = str(payload.get("message", "")).lower()
            if "idiot" in msg or "hurt you" in msg:
                return AIResponse(
                    text=json.dumps(
                        {
                            "allowed": False,
                            "categories": ["abuse"],
                            "reason": "Abusive language detected.",
                        }
                    ),
                    model="mock-e2e",
                    provider="mock-e2e",
                )
            return AIResponse(
                text=json.dumps(
                    {"allowed": True, "categories": [], "reason": "Safe fan chat."}
                ),
                model="mock-e2e",
                provider="mock-e2e",
            )
        if "Question:" in user_prompt:
            facts = json.loads(
                user_prompt.split("Verified match data (use ONLY these facts):\n", 1)[1]
            )
            return AIResponse(
                text=f"Current score is {facts['runs']}/{facts['wickets']} in {facts['overs']} overs.",
                model="mock-e2e",
                provider="mock-e2e",
            )
        return AIResponse(
            text="Solid stroke into the gap for a dot ball.",
            model="mock-e2e",
            provider="mock-e2e",
        )


class ZeroRunRandom:
    def choices(self, population, weights=None, *, k=1):
        selected = "normal" if population[0] == "normal" else 0
        return [selected for _ in range(k)]

    def random(self) -> float:
        return 1.0


class FailingRedis:
    async def eval(self, *args, **kwargs):
        raise RedisError("Simulated Redis outage")


class FailingCommentaryProvider(AIProvider):
    @property
    def provider_name(self) -> str:
        return "failing"

    async def generate_text(self, **kwargs) -> AIResponse:
        raise AIProviderError("AI provider disconnected")


async def _cleanup_match(match_id) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(LeaderboardOutbox).where(LeaderboardOutbox.match_id == match_id)
            )
            await session.execute(
                delete(BallOutbox).where(BallOutbox.match_id == match_id)
            )
            await session.execute(
                delete(OverResult).where(OverResult.match_id == match_id)
            )
            await session.execute(
                delete(Prediction).where(Prediction.match_id == match_id)
            )
            await session.execute(
                delete(ChatMessage).where(ChatMessage.match_id == match_id)
            )
            await session.execute(delete(Ball).where(Ball.match_id == match_id))
            await session.execute(delete(Innings).where(Innings.match_id == match_id))
            await session.execute(delete(Match).where(Match.id == match_id))


async def _cleanup_users(*user_ids) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            for uid in user_ids:
                await session.execute(delete(User).where(User.id == uid))


@pytest.mark.asyncio
async def test_complete_end_to_end_user_journey() -> None:
    """Covers the full 16-step user journey across auth, WS, commentary, predictions, leaderboard, chat, moderation, and Ask AI."""
    slug = f"e2e-{uuid4()}"
    email = f"e2e-{uuid4()}@example.com"
    password = "StrongPassword123!"
    user_id = None

    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="E2E Championship Match",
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
            match_id = match.id

    ai_provider = ScriptedE2EAIProvider()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)

    async with running_api() as base_url:
        app.state.moderation_service = ModerationService(ai_provider)
        app.state.match_qa_service = MatchQAService(ai_provider)
        app.state.chat_rate_limiter = ChatRateLimiter(
            redis=redis, max_messages=5, window_seconds=10
        )
        ws = await open_ready_socket(base_url, match_identifier=slug)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                # 1. Signup
                signup_resp = await client.post(
                    "/api/auth/signup",
                    json={"email": email, "password": password, "name": "E2E Fan"},
                )
                assert signup_resp.status_code == 200
                user_id = signup_resp.json()["user"]["id"]
                assert settings.auth_cookie_name in signup_resp.cookies

                # 2. Login (HttpOnly cookie set + JWT returned)
                login_resp = await client.post(
                    "/api/auth/login",
                    json={"email": email, "password": password},
                )
                assert login_resp.status_code == 200
                set_cookie_header = login_resp.headers.get("set-cookie", "").lower()
                assert "httponly" in set_cookie_header
                me_resp = await client.get("/api/auth/me")
                assert me_resp.status_code == 200
                assert me_resp.json()["email"] == email

                # 3 & 4. Match list & scoreboard load
                matches_resp = await client.get("/api/matches")
                assert matches_resp.status_code == 200
                e2e_match = next(m for m in matches_resp.json() if m["id"] == slug)
                assert e2e_match["score"] is not None

                # 8. Submit over 1 prediction before first ball
                pred_resp = await client.post(
                    f"/api/matches/{slug}/predictions",
                    json={"innings": 1, "over": 1, "bucket": "0-5"},
                )
                assert pred_resp.status_code == 201

                # 6 & 9. Deliver first ball -> arrives on WS and locks over 1 predictions
                simulator = Simulator(
                    rng=ZeroRunRandom(), max_overs=2, match_slug=slug
                )
                first_ball = await simulator.tick_once()
                ws_ball = await asyncio.wait_for(receive_ball(ws), timeout=3)
                assert ws_ball["type"] == "ball"
                assert ws_ball["seq"] == first_ball.seq

                locked_resp = await client.post(
                    f"/api/matches/{slug}/predictions",
                    json={"innings": 1, "over": 1, "bucket": "6-10"},
                )
                assert locked_resp.status_code == 409

                # 7. Async commentary worker processes job and emits commentary event
                worker = CommentaryWorker(
                    AsyncSessionLocal,
                    CommentaryService(ai_provider, max_retries=0),
                    publisher=redis,
                    concurrency=2,
                )
                processed = await worker.run_once()
                assert processed >= 1

                # 10, 11, 12. Complete over 1 (5 more balls) -> points scored -> leaderboard updates
                for _ in range(5):
                    await simulator.tick_once()

                leaderboard_resp = await client.get(
                    f"/api/matches/{slug}/leaderboard"
                )
                assert leaderboard_resp.status_code == 200
                entries = leaderboard_resp.json()
                assert len(entries) == 1
                assert entries[0]["user_id"] == user_id
                assert entries[0]["total_points"] == 10
                assert entries[0]["rank"] == 1

                # Verify /predictions/me reflects earned points
                my_preds = await client.get(f"/api/matches/{slug}/predictions/me")
                assert my_preds.status_code == 200
                assert my_preds.json()[0]["points"] == 10

                # 13 & 14. Approved chat passes; abusive chat rejected (422)
                ok_chat = await client.post(
                    f"/api/matches/{slug}/chat",
                    json={"text": "Brilliant bowling display!"},
                )
                assert ok_chat.status_code == 201
                bad_chat = await client.post(
                    f"/api/matches/{slug}/chat",
                    json={"text": "You idiot!"},
                )
                assert bad_chat.status_code == 422

                # 15 & 16. Ask the Match returns grounded answer from verified DB facts
                ask_resp = await client.post(
                    f"/api/matches/{slug}/ask",
                    json={"question": "What is the current score?"},
                )
                assert ask_resp.status_code == 200
                assert "0/0" in ask_resp.json()["answer"]

                # Logout clears HttpOnly cookie
                logout_resp = await client.post("/api/auth/logout")
                assert logout_resp.status_code == 200
                assert (await client.get("/api/auth/me")).status_code == 401
        finally:
            await ws.close()
            if user_id:
                await redis.delete(f"krikbuzz:chat:ratelimit:{user_id}")
            await redis.aclose()
            await _cleanup_match(match_id)
            if user_id:
                await _cleanup_users(user_id)


@pytest.mark.asyncio
async def test_concurrent_duplicate_signup_allows_exactly_one() -> None:
    email = f"race-{uuid4()}@example.com"
    created_ids: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            responses = await asyncio.gather(
                *(
                    client.post(
                        "/api/auth/signup",
                        json={
                            "email": email,
                            "password": "StrongPassword123!",
                            "name": f"Fan {i}",
                        },
                    )
                    for i in range(5)
                )
            )
        statuses = sorted(r.status_code for r in responses)
        assert statuses == [200, 409, 409, 409, 409]
        for r in responses:
            if r.status_code == 200:
                created_ids.append(r.json()["user"]["id"])
    finally:
        if created_ids:
            await _cleanup_users(*created_ids)
        await engine.dispose()


@pytest.mark.asyncio
async def test_websocket_origin_validation_and_security_headers() -> None:
    async with running_api() as base_url:
        # Disallowed browser Origin must be rejected before accept with HTTP 403
        with pytest.raises(InvalidStatus) as rejected:
            ws = await connect(
                f"{base_url}/ws?matchId=demo&since=0",
                origin="https://evil.example.com",
                open_timeout=5,
                close_timeout=1,
            )
            await ws.recv()
        assert rejected.value.response.status_code == 403

        # Allowed configured origin succeeds
        allowed_origin = settings.cors_origin_list[0]
        ws_ok = await connect(
            f"{base_url}/ws?matchId=demo&since=0",
            origin=allowed_origin,
            open_timeout=5,
            close_timeout=1,
        )
        await ws_ok.close()

        # Verify security headers & SQL-injection-like identifier safety
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            health = await client.get("/api/health")
            assert health.headers.get("x-content-type-options") == "nosniff"
            assert health.headers.get("x-frame-options") == "DENY"
            assert (
                health.headers.get("referrer-policy")
                == "strict-origin-when-cross-origin"
            )

            sqli = await client.get("/api/matches/' OR 1=1 --/balls")
            assert sqli.status_code == 404
            assert "traceback" not in sqli.text.lower()


@pytest.mark.asyncio
async def test_failure_resilience_redis_outage_slow_consumer_and_failed_job_observability() -> None:
    # 1. Redis outage during chat rate limit falls back safely to in-memory window
    limiter = ChatRateLimiter(
        redis=FailingRedis(),  # type: ignore[arg-type]
        max_messages=5,
        window_seconds=10,
    )
    user_key = f"failover-{uuid4()}"
    for _ in range(5):
        assert await limiter.allow(user_key) is True
    assert await limiter.allow(user_key) is False

    # 2. Slow WebSocket consumer on commentary/chat queue does NOT overflow/disconnect ball stream
    manager = ConnectionManager(queue_size=2)
    client = await manager.register(
        websocket=None,  # type: ignore[arg-type]
        match_identifier="demo",
        match_id=uuid4(),
        since=0,
    )
    now = datetime.now(timezone.utc)
    for i in range(10):
        await manager.publish_commentary(
            RealtimeCommentaryEvent(
                event_id=uuid4(),
                match_id="demo",
                ball_id=uuid4(),
                seq=i + 1,
                innings=1,
                over=1,
                ball=1,
                commentary=f"Line {i}",
                source="ai",
                timestamp=now,
            )
        )
        await manager.publish_chat(
            "demo",
            RealtimeChatEvent(
                message=ChatMessageEventPayload(
                    id=uuid4(),
                    user_id=uuid4(),
                    name="Fan",
                    text=f"Msg {i}",
                    created_at=now,
                )
            ),
        )
    assert not client.overflowed.is_set()
    assert client.commentary_queue.qsize() == 2
    assert client.chat_queue.qsize() == 2

    # 3. Failed commentary generation is logged and observable as 'fallback' in DB
    slug = f"fail-job-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Failure Observability Match",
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
            match_id = match.id

    try:
        ball = await Simulator(rng=ZeroRunRandom(), match_slug=slug).tick_once()
        async with AsyncSessionLocal() as session:
            job_id = await session.scalar(
                select(CommentaryJob.id).where(CommentaryJob.ball_id == ball.id)
            )
            assert job_id is not None

        worker = CommentaryWorker(
            AsyncSessionLocal,
            CommentaryService(
                FailingCommentaryProvider(),
                max_retries=1,
                retry_backoff_seconds=0,
            ),
            publisher=None,
        )
        await worker.process_job(job_id)

        async with AsyncSessionLocal() as session:
            stored_job = await session.get(CommentaryJob, job_id)
            stored_ball = await session.get(Ball, ball.id)
            assert stored_ball is not None
            assert stored_job is not None
            assert stored_job.status == "fallback"
            assert stored_job.source == "fallback"
            assert stored_job.attempts == 2
            assert stored_job.last_error is not None
            assert "disconnected" in stored_job.last_error.lower()
    finally:
        await _cleanup_match(match_id)
        await engine.dispose()
