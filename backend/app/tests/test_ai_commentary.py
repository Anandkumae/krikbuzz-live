import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import AsyncSessionLocal, engine
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.commentary_job import CommentaryJob
from app.models.innings import Innings
from app.models.match import Match
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderConfigurationError,
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
    AIResponse,
    get_ai_provider,
)
from app.services.ai.commentary_service import (
    BallCommentaryInput,
    CommentaryService,
    CommentaryWorker,
    build_commentary_user_prompt,
    build_fallback_commentary,
    enqueue_commentary_job,
)
from app.services.scoring import persist_delivery
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.teams import TEAM_A, TEAM_B
from app.tests.realtime_helpers import (
    current_high_water_mark,
    generate_ball,
    open_ready_socket,
    receive_ball,
    running_api,
)


class MockAIProvider(AIProvider):
    def __init__(
        self,
        *,
        responses: list[AIResponse | Exception] | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self._responses = list(responses or [])
        self.delay_seconds = delay_seconds
        self.calls: list[dict[str, object]] = []

    @property
    def provider_name(self) -> str:
        return "mock"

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
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
                "timeout_seconds": timeout_seconds,
                "json_mode": json_mode,
            }
        )
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        if not self._responses:
            return AIResponse(
                text="Crisp drive through the covers for four!",
                model="mock-model",
                provider="mock",
            )
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


class RecordingPublisher:
    def __init__(self, *, fail_times: int = 0) -> None:
        self.fail_times = fail_times
        self.published: list[tuple[str, dict[str, object]]] = []

    async def publish(self, channel: str, message: str) -> int:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise OSError("Simulated Redis outage")
        self.published.append((channel, json.loads(message)))
        return 1


def _sample_ball_input(**overrides) -> BallCommentaryInput:
    data = {
        "batter": "A. Rao",
        "bowler": "M. Patel",
        "batter_runs": 4,
        "extras": 0,
        "total_runs": 4,
        "extra_type": None,
        "is_wicket": False,
        "dismissal_type": None,
        "over_number": 2,
        "ball_number": 3,
    }
    data.update(overrides)
    return BallCommentaryInput(**data)


def test_provider_abstraction_and_sdk_isolation() -> None:
    cfg = Settings(
        jwt_secret="x" * 32,
        ai_provider="groq",
    )
    with pytest.raises(AIProviderConfigurationError, match="future support"):
        get_ai_provider(cfg)

    unknown_cfg = Settings(
        jwt_secret="x" * 32,
        ai_provider="unknown_vendor",
    )
    with pytest.raises(AIProviderConfigurationError, match="Unsupported"):
        get_ai_provider(unknown_cfg)

    ai_dir = Path(__file__).resolve().parents[1] / "services" / "ai"
    for path in ai_dir.glob("*.py"):
        if path.name == "gemini_provider.py":
            continue
        source = path.read_text(encoding="utf-8")
        assert "google.genai" not in source, (
            f"{path.name} must not depend on google.genai directly"
        )
        assert "from google import genai" not in source


def test_commentary_input_forbids_fabricated_statistics() -> None:
    with pytest.raises(ValidationError):
        _sample_ball_input(career_average=52.4)

    with pytest.raises(ValidationError):
        _sample_ball_input(partnership_runs=75)

    prompt = build_commentary_user_prompt(_sample_ball_input())
    assert "career_average" not in prompt
    assert "partnership" not in prompt
    assert "A. Rao" in prompt
    assert "M. Patel" in prompt
    json_part = json.loads(prompt.split("\n", 1)[1])
    assert set(json_part.keys()) == {
        "batter",
        "bowler",
        "batter_runs",
        "extras",
        "total_runs",
        "extra_type",
        "is_wicket",
        "dismissal_type",
        "over_number",
        "ball_number",
    }


@pytest.mark.asyncio
async def test_commentary_service_returns_valid_ai_output_structure() -> None:
    provider = MockAIProvider(
        responses=[
            AIResponse(
                text='"A. Rao punches M. Patel neatly for 4!"',
                model="mock-gemini",
                provider="mock",
            )
        ]
    )
    service = CommentaryService(provider, max_retries=2, retry_backoff_seconds=0)
    result = await service.generate_commentary(_sample_ball_input())

    assert result.source == "ai"
    assert result.model == "mock-gemini"
    assert result.attempts == 1
    assert result.error is None
    assert result.commentary == "A. Rao punches M. Patel neatly for 4!"


@pytest.mark.asyncio
async def test_commentary_service_retries_on_provider_failure_and_uses_fallback() -> None:
    provider = MockAIProvider(
        responses=[
            AIProviderError("temporary 503"),
            AIProviderError("still down"),
            AIProviderError("down again"),
        ]
    )
    service = CommentaryService(provider, max_retries=2, retry_backoff_seconds=0)
    ball_input = _sample_ball_input()
    result = await service.generate_commentary(ball_input)

    assert len(provider.calls) == 3
    assert result.source == "fallback"
    assert result.attempts == 3
    assert result.error is not None
    assert result.commentary == build_fallback_commentary(ball_input)
    assert "A. Rao" in result.commentary
    assert "M. Patel" in result.commentary
    assert "FOUR" in result.commentary


@pytest.mark.asyncio
async def test_commentary_service_handles_timeout_and_falls_back() -> None:
    provider = MockAIProvider(
        responses=[
            AIProviderTimeoutError("timed out"),
            AIProviderTimeoutError("timed out"),
        ]
    )
    service = CommentaryService(
        provider,
        timeout_seconds=0.1,
        max_retries=1,
        retry_backoff_seconds=0,
    )
    ball_input = _sample_ball_input(
        batter_runs=0, total_runs=0, is_wicket=True, dismissal_type="bowled"
    )
    result = await service.generate_commentary(ball_input)

    assert len(provider.calls) == 2
    assert result.source == "fallback"
    assert "WICKET" in result.commentary
    assert "bowled" in result.commentary


@pytest.mark.asyncio
async def test_commentary_service_rejects_invented_numeric_statistics() -> None:
    provider = MockAIProvider(
        responses=[
            AIResponse(
                text="A. Rao smashes 4 to reach his 50 off 28 balls!",
                model="mock-gemini",
                provider="mock",
            ),
            AIResponse(
                text="Another boundary takes him to 100 career sixes!",
                model="mock-gemini",
                provider="mock",
            ),
        ]
    )
    service = CommentaryService(provider, max_retries=1, retry_backoff_seconds=0)
    result = await service.generate_commentary(_sample_ball_input())

    assert result.source == "fallback"
    assert "50" not in result.commentary
    assert "28" not in result.commentary
    assert "100" not in result.commentary


@pytest.mark.asyncio
async def test_one_commentary_job_per_ball_and_ball_preserved(
    db_session: AsyncSession,
) -> None:
    match = Match(
        slug=f"comm-unit-{uuid4()}",
        name="Commentary unit match",
        team_a=TEAM_A.name,
        team_b=TEAM_B.name,
        status="live",
        current_innings=1,
        current_cycle=1,
    )
    db_session.add(match)
    await db_session.flush()
    innings = Innings(
        match_id=match.id,
        innings_number=1,
        cycle_number=1,
        batting_team=TEAM_A.name,
        bowling_team=TEAM_B.name,
        status="in_progress",
    )
    db_session.add(innings)
    await db_session.flush()

    ball = await persist_delivery(
        db_session,
        match_id=match.id,
        innings=innings,
        batter="A. Rao",
        bowler="M. Patel",
        outcome=DeliveryOutcome(4, 0, None, True, False, None, False),
        legal_balls_before=0,
    )
    # Re-enqueuing for the same ball must remain idempotent (strictly 1 job per ball)
    await enqueue_commentary_job(
        db_session,
        ball=ball,
        match_identifier=match.slug,
        innings_number=1,
    )
    await db_session.flush()

    job_count = await db_session.scalar(
        select(func.count(CommentaryJob.id)).where(CommentaryJob.ball_id == ball.id)
    )
    assert job_count == 1
    job = await db_session.scalar(
        select(CommentaryJob).where(CommentaryJob.ball_id == ball.id)
    )
    assert job is not None
    assert job.status == "pending"
    assert job.seq == ball.seq
    assert set(job.ball_data.keys()) == {
        "batter",
        "bowler",
        "batter_runs",
        "extras",
        "total_runs",
        "extra_type",
        "is_wicket",
        "dismissal_type",
        "over_number",
        "ball_number",
    }


@pytest.mark.asyncio
async def test_commentary_worker_updates_ball_and_publishes_event() -> None:
    slug = f"comm-worker-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Worker test match",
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
            ball = await persist_delivery(
                session,
                match_id=match.id,
                innings=innings,
                batter="A. Rao",
                bowler="M. Patel",
                outcome=DeliveryOutcome(6, 0, None, True, False, None, False),
                legal_balls_before=0,
            )
            match_id = match.id
            ball_id = ball.id
            job_id = await session.scalar(
                select(CommentaryJob.id).where(CommentaryJob.ball_id == ball_id)
            )
            assert job_id is not None

    try:
        provider = MockAIProvider(
            responses=[
                AIResponse(
                    text="Huge hit by A. Rao off M. Patel, cleared for 6!",
                    model="mock-gemini",
                    provider="mock",
                )
            ]
        )
        service = CommentaryService(provider, max_retries=1, retry_backoff_seconds=0)
        publisher = RecordingPublisher(fail_times=1)
        worker = CommentaryWorker(
            AsyncSessionLocal,
            service,
            publisher=publisher,
            concurrency=2,
        )

        # First process claims and generates; Redis publish fails once
        await worker.process_job(job_id)
        async with AsyncSessionLocal() as session:
            stored_ball = await session.get(Ball, ball_id)
            stored_job = await session.get(CommentaryJob, job_id)
            assert stored_ball is not None
            assert stored_ball.commentary == "Huge hit by A. Rao off M. Patel, cleared for 6!"
            assert stored_job is not None
            assert stored_job.status == "completed"
            assert stored_job.source == "ai"
            assert stored_job.published_at is None

        # Retry publish does not call AI provider a second time
        published_count = await worker.publish_pending_events()
        assert published_count == 1
        assert len(provider.calls) == 1
        channel, payload = publisher.published[0]
        assert channel == f"match:{slug}:commentary"
        assert payload["type"] == "commentary"
        assert payload["matchId"] == slug
        assert payload["ballId"] == str(ball_id)
        assert payload["commentary"] == "Huge hit by A. Rao off M. Patel, cleared for 6!"
        assert payload["source"] == "ai"
    finally:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    delete(BallOutbox).where(BallOutbox.match_id == match_id)
                )
                await session.execute(delete(Ball).where(Ball.match_id == match_id))
                await session.execute(
                    delete(Innings).where(Innings.match_id == match_id)
                )
                await session.execute(delete(Match).where(Match.id == match_id))
        await engine.dispose()


@pytest.mark.asyncio
async def test_disconnected_ai_provider_does_not_block_live_balls_over_websocket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failing_provider = MockAIProvider(
        responses=[AIProviderError("AI provider disconnected")] * 20
    )
    failing_service = CommentaryService(
        failing_provider,
        timeout_seconds=0.2,
        max_retries=1,
        retry_backoff_seconds=0,
    )
    monkeypatch.setattr(
        "app.main.get_ai_provider",
        lambda *_args, **_kwargs: failing_provider,
    )

    async with running_api() as base_url:
        app.state.commentary_service = failing_service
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
    await engine.dispose()


@pytest.mark.asyncio
async def test_commentary_service_opens_circuit_breaker_on_429_rate_limit() -> None:
    provider = MockAIProvider(
        responses=[
            AIProviderRateLimitError("429 quota exceeded", retry_after_seconds=60.0),
            AIResponse(
                text="Should not be called during cooldown.",
                model="mock-gemini",
                provider="mock",
            ),
        ]
    )
    service = CommentaryService(
        provider,
        max_retries=2,
        retry_backoff_seconds=0,
        rate_limit_cooldown_seconds=60.0,
    )
    ball_input = _sample_ball_input()

    first = await service.generate_commentary(ball_input)
    second = await service.generate_commentary(ball_input)

    # First call hits 429 and stops immediately (NO retries); second call skips provider completely
    assert len(provider.calls) == 1
    assert first.source == "fallback"
    assert first.attempts == 1
    assert second.source == "fallback"
    assert second.attempts == 1
    assert second.error is not None
    assert "cooldown" in second.error.lower()
