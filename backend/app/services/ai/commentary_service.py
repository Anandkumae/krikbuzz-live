import asyncio
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.ball import Ball
from app.models.commentary_job import CommentaryJob
from app.schemas.realtime import RealtimeCommentaryEvent
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderError,
    AIProviderRateLimitError,
    AIProviderTimeoutError,
)
from app.services.ai.budget import AIBudgetManager
from app.services.ai.prompts import COMMENTARY_SYSTEM_PROMPT

logger = logging.getLogger(__name__)

COMMENTARY_CHANNEL = "match:{match_identifier}:commentary"
COMMENTARY_CHANNEL_PATTERN = "match:*:commentary"
NUMBER_PATTERN = re.compile(r"\b\d+(?:\.\d+)?\b")
MAX_COMMENTARY_LENGTH = 500


class CommentaryPublisher(Protocol):
    async def publish(self, channel: str, message: str) -> object: ...


class BallCommentaryInput(BaseModel):
    """Strictly restricted input schema containing ONLY single-ball data."""

    model_config = ConfigDict(extra="forbid")

    batter: str = Field(min_length=1, max_length=120)
    bowler: str = Field(min_length=1, max_length=120)
    batter_runs: int = Field(ge=0)
    extras: int = Field(ge=0)
    total_runs: int = Field(ge=0)
    extra_type: str | None = None
    is_wicket: bool = False
    dismissal_type: str | None = None
    over_number: int = Field(ge=1)
    ball_number: int = Field(ge=1, le=6)

    @classmethod
    def from_ball(cls, ball: Ball) -> "BallCommentaryInput":
        return cls(
            batter=ball.batter,
            bowler=ball.bowler,
            batter_runs=ball.batter_runs,
            extras=ball.extras,
            total_runs=ball.total_runs,
            extra_type=ball.extra_type,
            is_wicket=ball.is_wicket,
            dismissal_type=ball.dismissal_type,
            over_number=ball.over_number,
            ball_number=ball.ball_number,
        )


class CommentaryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    commentary: str = Field(min_length=1, max_length=MAX_COMMENTARY_LENGTH)
    source: Literal["ai", "fallback"]
    model: str | None = None
    attempts: int = Field(ge=1)
    error: str | None = None


class CommentaryValidationError(ValueError):
    """Raised when generated commentary violates grounding or format rules."""


def _normalize_number(raw: str) -> str:
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        return raw
    normalized = format(dec.normalize(), "f")
    return normalized if normalized != "-0" else "0"


def _allowed_ball_numbers(ball_input: BallCommentaryInput) -> set[str]:
    values = {
        ball_input.over_number,
        ball_input.over_number - 1,
        ball_input.ball_number,
        ball_input.batter_runs,
        ball_input.extras,
        ball_input.total_runs,
    }
    allowed = {_normalize_number(str(v)) for v in values}
    allowed.add(_normalize_number(f"{ball_input.over_number - 1}.{ball_input.ball_number}"))
    allowed.add(_normalize_number(f"{ball_input.over_number}.{ball_input.ball_number}"))
    return allowed


def validate_commentary(text: str, ball_input: BallCommentaryInput) -> str:
    """Clean and validate generated commentary against the supplied ball data."""
    cleaned = " ".join(text.strip().split())
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        raise CommentaryValidationError("Generated commentary is empty")
    if len(cleaned) > MAX_COMMENTARY_LENGTH:
        raise CommentaryValidationError("Generated commentary exceeds maximum length")

    allowed = _allowed_ball_numbers(ball_input)
    for token in NUMBER_PATTERN.findall(cleaned):
        if _normalize_number(token) not in allowed:
            raise CommentaryValidationError(
                f"Ungrounded numeric claim {token!r} in commentary"
            )
    return cleaned


def build_fallback_commentary(ball_input: BallCommentaryInput) -> str:
    """Deterministic commentary built strictly from supplied ball data."""
    prefix = f"{ball_input.over_number - 1}.{ball_input.ball_number}"
    if ball_input.is_wicket:
        dismissal = (ball_input.dismissal_type or "out").replace("_", " ")
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"WICKET ({dismissal})!"
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.extra_type == "wide":
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"wide, {ball_input.total_runs} extra run(s)."
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.extra_type == "no_ball":
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"no-ball, {ball_input.total_runs} run(s)."
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.extra_type in ("bye", "leg_bye"):
        label = ball_input.extra_type.replace("_", "-")
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"{ball_input.extras} {label} run(s)."
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.batter_runs == 6:
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"SIX over the boundary!"
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.batter_runs == 4:
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
            f"FOUR to the boundary!"
        )[:MAX_COMMENTARY_LENGTH]
    if ball_input.batter_runs == 0:
        return (
            f"{prefix} {ball_input.bowler} to {ball_input.batter}: dot ball."
        )[:MAX_COMMENTARY_LENGTH]
    return (
        f"{prefix} {ball_input.bowler} to {ball_input.batter}: "
        f"{ball_input.batter_runs} run(s)."
    )[:MAX_COMMENTARY_LENGTH]


def build_commentary_user_prompt(ball_input: BallCommentaryInput) -> str:
    payload = ball_input.model_dump()
    return (
        "Generate one short cricket commentary line using ONLY this ball data:\n"
        f"{json.dumps(payload, sort_keys=True)}"
    )


def is_key_commentary_event(ball_input: BallCommentaryInput) -> bool:
    """Return True for high-impact deliveries worthy of spending an AI API call."""
    return (
        ball_input.is_wicket
        or ball_input.batter_runs in (4, 6)
    )


class CommentaryService:
    """Generates short, grounded per-ball commentary with budget gating, retries, and fallback."""

    def __init__(
        self,
        provider: AIProvider | None,
        *,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        retry_backoff_seconds: float | None = None,
        rate_limit_cooldown_seconds: float | None = None,
        budget: AIBudgetManager | None = None,
        only_key_events: bool | None = None,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = (
            settings.ai_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        self.max_retries = (
            settings.ai_max_retries if max_retries is None else max_retries
        )
        self.retry_backoff_seconds = (
            settings.ai_retry_backoff_seconds
            if retry_backoff_seconds is None
            else retry_backoff_seconds
        )
        self.rate_limit_cooldown_seconds = (
            settings.ai_rate_limit_cooldown_seconds
            if rate_limit_cooldown_seconds is None
            else rate_limit_cooldown_seconds
        )
        self.budget = budget
        self.only_key_events = (
            (settings.ai_commentary_only_key_events if budget is not None else False)
            if only_key_events is None
            else only_key_events
        )
        self._rate_limited_until: float = 0.0
        self._consecutive_429s: int = 0

    async def generate_commentary(
        self,
        ball_input: BallCommentaryInput,
    ) -> CommentaryResult:
        if self.provider is None:
            fallback = build_fallback_commentary(ball_input)
            return CommentaryResult(
                commentary=fallback,
                source="fallback",
                model=None,
                attempts=1,
                error="AI provider is not configured",
            )

        # Selective AI usage: routine dots/singles/twos use fast deterministic commentary
        if self.only_key_events and not is_key_commentary_event(ball_input):
            return CommentaryResult(
                commentary=build_fallback_commentary(ball_input),
                source="fallback",
                model=None,
                attempts=1,
                error=None,
            )

        # Shared quota manager: checks cooldown, daily commentary budget, and RPM pacing
        if self.budget is not None:
            allowed, reason = await self.budget.can_call_commentary()
            if not allowed:
                return CommentaryResult(
                    commentary=build_fallback_commentary(ball_input),
                    source="fallback",
                    model=None,
                    attempts=1,
                    error=reason,
                )
        else:
            now_monotonic = time.monotonic()
            if now_monotonic < self._rate_limited_until:
                remaining = int(self._rate_limited_until - now_monotonic)
                return CommentaryResult(
                    commentary=build_fallback_commentary(ball_input),
                    source="fallback",
                    model=None,
                    attempts=1,
                    error=f"Rate-limit cooldown active ({remaining}s remaining)",
                )

        user_prompt = build_commentary_user_prompt(ball_input)
        total_attempts = self.max_retries + 1
        last_error: str = "Unknown commentary error"

        for attempt in range(1, total_attempts + 1):
            try:
                if self.budget is not None:
                    await self.budget.mark_call_started("commentary")
                response = await self.provider.generate_text(
                    system_prompt=COMMENTARY_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    temperature=0.3,
                    max_output_tokens=100,
                    timeout_seconds=self.timeout_seconds,
                )
                if self.budget is not None:
                    self.budget.record_success()
                else:
                    self._consecutive_429s = 0
                    self._rate_limited_until = 0.0
                commentary = validate_commentary(response.text, ball_input)
                return CommentaryResult(
                    commentary=commentary,
                    source="ai",
                    model=response.model,
                    attempts=attempt,
                    error=None,
                )
            except AIProviderRateLimitError as exc:
                if self.budget is not None:
                    self.budget.record_rate_limit(exc.retry_after_seconds)
                else:
                    self._consecutive_429s += 1
                    escalated = min(
                        settings.ai_rate_limit_max_cooldown_seconds,
                        self.rate_limit_cooldown_seconds
                        * (3 ** (self._consecutive_429s - 1)),
                    )
                    cooldown = max(escalated, exc.retry_after_seconds)
                    self._rate_limited_until = time.monotonic() + cooldown
                    logger.warning(
                        "Commentary AI rate-limited (429 #%d); pausing AI calls for %.0fs and using fallback.",
                        self._consecutive_429s,
                        cooldown,
                    )
                return CommentaryResult(
                    commentary=build_fallback_commentary(ball_input),
                    source="fallback",
                    model=None,
                    attempts=attempt,
                    error=str(exc)[:500],
                )
            except (AIProviderTimeoutError, AIProviderError, CommentaryValidationError) as exc:
                last_error = str(exc)[:500]
                logger.warning(
                    "Commentary generation attempt %d/%d failed for over %d.%d: %s",
                    attempt,
                    total_attempts,
                    ball_input.over_number - 1,
                    ball_input.ball_number,
                    last_error,
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"[:500]
                logger.exception(
                    "Unexpected commentary generation error on attempt %d/%d",
                    attempt,
                    total_attempts,
                )

            if attempt < total_attempts and self.retry_backoff_seconds > 0:
                delay = self.retry_backoff_seconds * (2 ** (attempt - 1))
                await asyncio.sleep(delay)

        fallback = build_fallback_commentary(ball_input)
        logger.error(
            "Commentary job exhausted %d attempt(s) for %s to %s (%d.%d); using fallback. Last error: %s",
            total_attempts,
            ball_input.bowler,
            ball_input.batter,
            ball_input.over_number - 1,
            ball_input.ball_number,
            last_error,
        )
        return CommentaryResult(
            commentary=fallback,
            source="fallback",
            model=None,
            attempts=total_attempts,
            error=last_error,
        )


async def enqueue_commentary_job(
    session: AsyncSession,
    *,
    ball: Ball,
    match_identifier: str,
    innings_number: int,
    max_attempts: int | None = None,
) -> None:
    """Enqueue exactly one async commentary job for a persisted ball inside the DB tx.

    Makes ZERO external API calls.
    """
    ball_input = BallCommentaryInput.from_ball(ball)
    attempts_limit = (
        settings.ai_max_retries + 1 if max_attempts is None else max_attempts
    )
    statement = (
        insert(CommentaryJob)
        .values(
            id=uuid.uuid4(),
            match_id=ball.match_id,
            ball_id=ball.id,
            match_identifier=match_identifier,
            innings_number=innings_number,
            seq=ball.seq,
            ball_data=ball_input.model_dump(),
            status="pending",
            attempts=0,
            max_attempts=attempts_limit,
        )
        .on_conflict_do_nothing(index_elements=[CommentaryJob.ball_id])
    )
    await session.execute(statement)


def _build_commentary_event(job: CommentaryJob) -> RealtimeCommentaryEvent:
    ball_data = BallCommentaryInput.model_validate(job.ball_data)
    source: Literal["ai", "fallback"] = (
        "ai" if job.source == "ai" else "fallback"
    )
    return RealtimeCommentaryEvent(
        event_id=job.id,
        match_id=job.match_identifier,
        ball_id=job.ball_id,
        seq=job.seq,
        innings=job.innings_number,
        over=ball_data.over_number,
        ball=ball_data.ball_number,
        commentary=job.commentary or build_fallback_commentary(ball_data),
        source=source,
        timestamp=job.completed_at or datetime.now(timezone.utc),
    )


class CommentaryWorker:
    """Async background worker that processes queued commentary jobs safely.

    - Bounded concurrency via asyncio.Semaphore
    - Row claiming with FOR UPDATE SKIP LOCKED (no locks held during AI calls)
    - Updates Ball.commentary and publishes a separate commentary event
    - Retries failed event publications without regenerating commentary
    - Never crashes or blocks the ball simulator pipeline
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        commentary_service: CommentaryService,
        publisher: CommentaryPublisher | None = None,
        *,
        concurrency: int | None = None,
        poll_seconds: float | None = None,
        stale_after_seconds: float | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.commentary_service = commentary_service
        self.publisher = publisher
        self.concurrency = (
            settings.ai_commentary_concurrency if concurrency is None else concurrency
        )
        self.poll_seconds = (
            settings.ai_commentary_poll_seconds if poll_seconds is None else poll_seconds
        )
        default_stale = max(
            30.0,
            commentary_service.timeout_seconds * (commentary_service.max_retries + 2) + 10.0,
        )
        self.stale_after_seconds = (
            default_stale if stale_after_seconds is None else stale_after_seconds
        )
        self._semaphore = asyncio.Semaphore(self.concurrency)
        self._in_flight: set[asyncio.Task[None]] = set()

    async def recover_stale_jobs(self) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=self.stale_after_seconds
        )
        async with self.session_factory() as session:
            async with session.begin():
                result = await session.execute(
                    update(CommentaryJob)
                    .where(
                        CommentaryJob.status == "processing",
                        CommentaryJob.updated_at < cutoff,
                    )
                    .values(
                        status="pending",
                        updated_at=datetime.now(timezone.utc),
                    )
                )
                return int(result.rowcount or 0)

    async def claim_jobs(self, limit: int) -> list[uuid.UUID]:
        if limit <= 0:
            return []
        async with self.session_factory() as session:
            async with session.begin():
                jobs = (
                    await session.scalars(
                        select(CommentaryJob)
                        .where(CommentaryJob.status == "pending")
                        .order_by(CommentaryJob.created_at, CommentaryJob.id)
                        .limit(limit)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
                now = datetime.now(timezone.utc)
                claimed_ids: list[uuid.UUID] = []
                for job in jobs:
                    job.status = "processing"
                    job.updated_at = now
                    claimed_ids.append(job.id)
                return claimed_ids

    async def process_job(self, job_id: uuid.UUID) -> None:
        async with self.session_factory() as session:
            job = await session.get(CommentaryJob, job_id)
            if job is None:
                return
            ball_input = BallCommentaryInput.model_validate(job.ball_data)
            ball_id = job.ball_id

        result = await self.commentary_service.generate_commentary(ball_input)
        now = datetime.now(timezone.utc)
        job_status = "completed" if result.source == "ai" else "fallback"

        async with self.session_factory() as session:
            async with session.begin():
                job = await session.get(CommentaryJob, job_id, with_for_update=True)
                if job is None:
                    return
                ball = await session.get(Ball, ball_id, with_for_update=True)
                if ball is not None:
                    ball.commentary = result.commentary
                job.commentary = result.commentary
                job.source = result.source
                job.status = job_status
                job.attempts = result.attempts
                job.last_error = result.error
                job.completed_at = now
                job.updated_at = now
                event = _build_commentary_event(job)

        await self._publish_event(job_id, event)

    async def _publish_event(
        self,
        job_id: uuid.UUID,
        event: RealtimeCommentaryEvent,
    ) -> bool:
        if self.publisher is None:
            return False
        channel = COMMENTARY_CHANNEL.format(match_identifier=event.match_id)
        try:
            await self.publisher.publish(
                channel,
                event.model_dump_json(by_alias=True),
            )
        except (RedisError, OSError):
            logger.warning(
                "Commentary event publish failed for job %s; will retry",
                job_id,
            )
            return False
        except Exception:
            logger.exception(
                "Unexpected error publishing commentary event for job %s",
                job_id,
            )
            return False

        now = datetime.now(timezone.utc)
        async with self.session_factory() as session:
            async with session.begin():
                await session.execute(
                    update(CommentaryJob)
                    .where(CommentaryJob.id == job_id)
                    .values(published_at=now, updated_at=now)
                )
        return True

    async def publish_pending_events(self, limit: int = 20) -> int:
        if self.publisher is None:
            return 0
        async with self.session_factory() as session:
            jobs = (
                await session.scalars(
                    select(CommentaryJob)
                    .where(
                        CommentaryJob.status.in_(("completed", "fallback")),
                        CommentaryJob.published_at.is_(None),
                    )
                    .order_by(CommentaryJob.completed_at, CommentaryJob.id)
                    .limit(limit)
                )
            ).all()
            events = [(job.id, _build_commentary_event(job)) for job in jobs]

        published = 0
        for job_id, event in events:
            if await self._publish_event(job_id, event):
                published += 1
        return published

    async def run_once(self) -> int:
        """Process currently available pending jobs (up to concurrency limit) and wait."""
        await self.recover_stale_jobs()
        claimed_ids = await self.claim_jobs(self.concurrency)
        if claimed_ids:
            async def _bounded(job_id: uuid.UUID) -> None:
                async with self._semaphore:
                    await self.process_job(job_id)

            await asyncio.gather(
                *(_bounded(job_id) for job_id in claimed_ids),
                return_exceptions=False,
            )
        await self.publish_pending_events()
        return len(claimed_ids)

    async def _run_job_task(self, job_id: uuid.UUID) -> None:
        try:
            async with self._semaphore:
                await self.process_job(job_id)
        except Exception:
            logger.exception("Unhandled error in commentary worker task for job %s", job_id)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        try:
            while not stop_event.is_set():
                try:
                    await self.recover_stale_jobs()
                    await self.publish_pending_events()
                    self._in_flight = {t for t in self._in_flight if not t.done()}
                    available_slots = self.concurrency - len(self._in_flight)
                    claimed_ids = (
                        await self.claim_jobs(available_slots)
                        if available_slots > 0
                        else []
                    )
                    for job_id in claimed_ids:
                        task = asyncio.create_task(self._run_job_task(job_id))
                        self._in_flight.add(task)
                    if claimed_ids:
                        continue
                except Exception:
                    logger.exception("Commentary worker loop iteration failed; retrying")
                try:
                    await asyncio.wait_for(
                        stop_event.wait(), timeout=self.poll_seconds
                    )
                except TimeoutError:
                    pass
        finally:
            if self._in_flight:
                for task in self._in_flight:
                    task.cancel()
                await asyncio.gather(*self._in_flight, return_exceptions=True)
                self._in_flight.clear()
