import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal, engine
from app.core.security import create_access_token
from app.main import app
from app.models.chat_message import ChatMessage
from app.models.match import Match
from app.models.user import User
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderTimeoutError,
    AIResponse,
)
from app.services.ai.moderation_service import ChatRateLimiter, ModerationService
from app.simulator.teams import TEAM_A, TEAM_B


class MockModerationProvider(AIProvider):
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls = 0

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
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return AIResponse(text=self.reply, model="mock-gemini", provider="mock-mod")


class RecordingRedis:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, object]]] = []

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, json.loads(message)))
        return 1


async def _seed_match_and_user() -> tuple[Match, User]:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            user = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="Chat Fan",
                role="fan",
            )
            match = Match(
                slug=f"chat-{uuid4()}",
                name="Chat Test Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            session.add_all((user, match))
            await session.flush()
            return match, user


async def _cleanup(match: Match, user: User) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(ChatMessage).where(ChatMessage.match_id == match.id)
            )
            await session.execute(delete(Match).where(Match.id == match.id))
            await session.execute(delete(User).where(User.id == user.id))
    await engine.dispose()


@pytest.mark.asyncio
async def test_chat_approved_message_is_persisted_and_broadcast() -> None:
    match, user = await _seed_match_and_user()
    recording_redis = RecordingRedis()
    previous_redis = getattr(app.state, "redis", None)
    try:
        app.state.redis = recording_redis
        app.state.chat_rate_limiter = ChatRateLimiter(redis=None)
        app.state.moderation_service = ModerationService(
            MockModerationProvider(
                json.dumps(
                    {
                        "allowed": True,
                        "categories": [],
                        "reason": "Friendly sports cheering.",
                    }
                )
            )
        )
        token = create_access_token(user)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post(
                f"/api/matches/{match.slug}/chat",
                json={"text": "What a brilliant boundary!"},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 201
        body = resp.json()
        assert body["text"] == "What a brilliant boundary!"
        assert body["moderation_status"] == "approved"

        async with AsyncSessionLocal() as session:
            messages = (
                await session.scalars(
                    select(ChatMessage).where(ChatMessage.match_id == match.id)
                )
            ).all()
        assert len(messages) == 1
        assert messages[0].moderation_status == "approved"

        assert len(recording_redis.published) == 1
        channel, event = recording_redis.published[0]
        assert channel == f"match:{match.slug}:chat"
        assert set(event.keys()) == {"type", "message"}
        assert event["type"] == "chat"
        msg = event["message"]
        assert set(msg.keys()) == {"id", "user_id", "name", "text", "created_at"}
        assert msg["user_id"] == str(user.id)
        assert msg["name"] == "Chat Fan"
        assert msg["text"] == "What a brilliant boundary!"
    finally:
        app.state.redis = previous_redis
        await _cleanup(match, user)


@pytest.mark.asyncio
async def test_chat_abusive_message_returns_422_and_is_not_persisted_or_broadcast() -> None:
    match, user = await _seed_match_and_user()
    recording_redis = RecordingRedis()
    previous_redis = getattr(app.state, "redis", None)
    try:
        app.state.redis = recording_redis
        app.state.chat_rate_limiter = ChatRateLimiter(redis=None)
        app.state.moderation_service = ModerationService(
            MockModerationProvider(
                json.dumps(
                    {
                        "allowed": False,
                        "categories": ["abuse", "harassment"],
                        "reason": "Contains abusive harassment.",
                    }
                )
            )
        )
        token = create_access_token(user)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post(
                f"/api/matches/{match.slug}/chat",
                json={"text": "You are awful, get out!"},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 422

        async with AsyncSessionLocal() as session:
            messages = (
                await session.scalars(
                    select(ChatMessage).where(ChatMessage.match_id == match.id)
                )
            ).all()
        assert messages == []
        assert recording_redis.published == []
    finally:
        app.state.redis = previous_redis
        await _cleanup(match, user)


@pytest.mark.asyncio
async def test_chat_moderation_timeout_fails_closed_without_persist_or_broadcast() -> None:
    match, user = await _seed_match_and_user()
    recording_redis = RecordingRedis()
    previous_redis = getattr(app.state, "redis", None)
    try:
        app.state.redis = recording_redis
        app.state.chat_rate_limiter = ChatRateLimiter(redis=None)
        app.state.moderation_service = ModerationService(
            MockModerationProvider(AIProviderTimeoutError("Moderation timed out")),
            timeout_seconds=0.1,
        )
        token = create_access_token(user)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post(
                f"/api/matches/{match.slug}/chat",
                json={"text": "Hello match chat"},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 503

        async with AsyncSessionLocal() as session:
            messages = (
                await session.scalars(
                    select(ChatMessage).where(ChatMessage.match_id == match.id)
                )
            ).all()
        assert messages == []
        assert recording_redis.published == []
    finally:
        app.state.redis = previous_redis
        await _cleanup(match, user)


@pytest.mark.asyncio
async def test_chat_requires_auth_and_enforces_5_per_10s_rate_limit() -> None:
    match, user = await _seed_match_and_user()
    recording_redis = RecordingRedis()
    previous_redis = getattr(app.state, "redis", None)
    try:
        app.state.redis = recording_redis
        app.state.chat_rate_limiter = ChatRateLimiter(
            redis=None, max_messages=5, window_seconds=10
        )
        app.state.moderation_service = ModerationService(
            MockModerationProvider(
                json.dumps({"allowed": True, "categories": [], "reason": "Safe"})
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            unauth = await client.post(
                f"/api/matches/{match.slug}/chat",
                json={"text": "Hello!"},
            )
            assert unauth.status_code == 401

            token = create_access_token(user)
            headers = {"Authorization": f"Bearer {token}"}
            for i in range(5):
                ok = await client.post(
                    f"/api/matches/{match.slug}/chat",
                    json={"text": f"Cheer {i + 1}"},
                    headers=headers,
                )
                assert ok.status_code == 201

            limited = await client.post(
                f"/api/matches/{match.slug}/chat",
                json={"text": "Cheer 6"},
                headers=headers,
            )
            assert limited.status_code == 429
            assert len(recording_redis.published) == 5
    finally:
        app.state.redis = previous_redis
        await _cleanup(match, user)
