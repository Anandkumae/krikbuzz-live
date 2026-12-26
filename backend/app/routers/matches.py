import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user, require_role
from app.dependencies.database import get_db
from app.core.config import settings
from app.core.rate_limit import SlidingWindowRateLimiter, get_client_ip
from app.models.ball import Ball
from app.models.chat_message import ChatMessage
from app.models.innings import Innings
from app.models.innings_summary import InningsSummary
from app.models.match import Match
from app.models.prediction import Prediction
from app.models.user import User
from app.realtime.redis_transport import CHAT_CHANNEL
from app.schemas.ai import AskMatchRequest, AskMatchResponse
from app.schemas.bonus import (
    InningsSummaryRead,
    PushSubscriptionCreate,
    PushSubscriptionDelete,
    PushSubscriptionRead,
    VapidPublicKeyResponse,
)
from app.schemas.chat_message import (
    ChatMessageCreate,
    ChatMessageEventPayload,
    ChatMessageRead,
)
from app.schemas.leaderboard import LeaderboardEntry, LeaderboardResponse
from app.schemas.match import MatchRead
from app.schemas.match_feed import BallsResponse
from app.schemas.prediction import PredictionCreate, PredictionRead
from app.schemas.realtime import RealtimeChatEvent
from app.schemas.simulator import SimulateRequest, SimulateResponse
from app.services.ai.base_provider import get_ai_provider
from app.services.ai.innings_summary_service import InningsSummaryService
from app.services.ai.match_qa_service import AskMatchNotFoundError, MatchQAService
from app.services.ai.moderation_service import ChatRateLimiter, ModerationService
from app.services.matches import get_match_by_identifier
from app.services.notifications import (
    delete_push_subscription,
    upsert_push_subscription,
)
from app.services.predictions import (
    DuplicatePredictionError,
    InvalidPredictionOverError,
    PredictionInningsNotFoundError,
    PredictionMatchNotFoundError,
    PredictionWindowClosedError,
    create_prediction,
    get_leaderboard,
)
from app.services.scoring import ball_event, score_innings
from app.services.simulator_control import SimulatorControlService
from app.simulator.lock import SimulatorAlreadyRunningError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/matches", tags=["matches"])


def _get_match_qa_service(request: Request) -> MatchQAService:
    service = getattr(request.app.state, "match_qa_service", None)
    if service is None:
        service = MatchQAService(get_ai_provider())
    return service


def _get_moderation_service(request: Request) -> ModerationService:
    service = getattr(request.app.state, "moderation_service", None)
    if service is None:
        service = ModerationService(get_ai_provider())
    return service


def _get_chat_rate_limiter(request: Request) -> ChatRateLimiter:
    limiter = getattr(request.app.state, "chat_rate_limiter", None)
    if limiter is None:
        limiter = ChatRateLimiter(getattr(request.app.state, "redis", None))
        request.app.state.chat_rate_limiter = limiter
    return limiter


def _get_simulator_control(request: Request) -> SimulatorControlService:
    control = getattr(request.app.state, "simulator_control", None)
    if control is None:
        control = SimulatorControlService(getattr(request.app.state, "redis", None))
        request.app.state.simulator_control = control
    return control


@router.get("", response_model=list[MatchRead])
async def list_matches(
    session: AsyncSession = Depends(get_db),
) -> list[MatchRead]:
    matches = (
        await session.scalars(select(Match).order_by(Match.created_at, Match.id))
    ).all()
    response: list[MatchRead] = []
    for match in matches:
        innings = await session.scalar(
            select(Innings).where(
                Innings.match_id == match.id,
                Innings.cycle_number == match.current_cycle,
                Innings.innings_number == match.current_innings,
            )
        ) if match.current_innings is not None else None
        score = await score_innings(session, innings) if innings is not None else None
        response.append(
            MatchRead(
                id=match.slug or str(match.id),
                name=match.name,
                team_a=match.team_a,
                team_b=match.team_b,
                status=match.status,
                current_innings=match.current_innings,
                current_cycle=match.current_cycle,
                score=score,
                created_at=match.created_at,
            )
        )
    return response


@router.get(
    "/{match_identifier}/balls",
    response_model=BallsResponse,
    summary="List replayable ball deliveries",
    description=(
        "Returns deliveries with `seq > since` sorted in ascending sequence order. "
        "Pass optional `limit` to paginate deterministically by advancing `since` to "
        "the last returned ball's `seq`."
    ),
    responses={404: {"description": "Match not found"}},
)
async def list_balls(
    match_identifier: str,
    since: int = Query(default=0, ge=0, description="Return deliveries strictly after this sequence"),
    limit: int | None = Query(
        default=None,
        ge=1,
        le=1000,
        description="Optional page size limit for deterministic cursor pagination",
    ),
    session: AsyncSession = Depends(get_db),
) -> BallsResponse:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    statement = (
        select(Ball, Innings)
        .join(Innings, Ball.innings_id == Innings.id)
        .where(Ball.match_id == match.id, Ball.seq > since)
        .order_by(Ball.seq.asc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    result = await session.execute(statement)
    return BallsResponse(
        balls=[ball_event(ball, innings) for ball, innings in result.all()]
    )


@router.post(
    "/{match_identifier}/predictions",
    response_model=PredictionRead,
    status_code=status.HTTP_201_CREATED,
)
async def submit_prediction(
    match_identifier: str,
    request: PredictionCreate,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("fan")),
) -> PredictionRead:
    try:
        prediction = await create_prediction(
            session,
            match_identifier=match_identifier,
            user=current_user,
            innings_number=request.innings,
            over_number=request.over,
            bucket=request.bucket,
        )
    except PredictionMatchNotFoundError:
        raise HTTPException(status_code=404, detail="Match not found") from None
    except PredictionInningsNotFoundError:
        raise HTTPException(status_code=404, detail="Innings not found") from None
    except InvalidPredictionOverError:
        raise HTTPException(
            status_code=422,
            detail="Over must be within the configured match over limit",
        ) from None
    except PredictionWindowClosedError:
        raise HTTPException(
            status_code=409,
            detail="Predictions are closed because this over has started or ended",
        ) from None
    except DuplicatePredictionError:
        raise HTTPException(
            status_code=409,
            detail="A prediction for this innings and over already exists",
        ) from None

    return PredictionRead(
        id=prediction.id,
        innings=request.innings,
        over=request.over,
        bucket=prediction.bucket,
        points=prediction.points,
        created_at=prediction.created_at,
    )


@router.get(
    "/{match_identifier}/predictions/me",
    response_model=list[PredictionRead],
    summary="List current user's predictions for a match",
)
async def list_my_predictions(
    match_identifier: str,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PredictionRead]:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    rows = (
        await session.execute(
            select(Prediction, Innings)
            .join(Innings, Prediction.innings_id == Innings.id)
            .where(
                Prediction.match_id == match.id,
                Prediction.user_id == current_user.id,
                Innings.cycle_number == match.current_cycle,
            )
            .order_by(Innings.innings_number.asc(), Prediction.over_number.asc())
        )
    ).all()
    return [
        PredictionRead(
            id=pred.id,
            innings=innings.innings_number,
            over=pred.over_number,
            bucket=pred.bucket,  # type: ignore[arg-type]
            points=pred.points,
            created_at=pred.created_at,
        )
        for pred, innings in rows
    ]


@router.get(
    "/{match_identifier}/leaderboard",
    response_model=LeaderboardResponse,
)
async def match_leaderboard(
    match_identifier: str,
    session: AsyncSession = Depends(get_db),
) -> list[LeaderboardEntry]:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    return await get_leaderboard(session, match_id=match.id)


@router.post(
    "/{match_identifier}/ask",
    response_model=AskMatchResponse,
    summary="Ask the Match (grounded Q&A)",
    description=(
        "Answers supported cricket questions strictly from verified PostgreSQL match "
        "data using predefined parameterized queries. Refuses unsupported or ungrounded "
        "questions with `I don't have enough verified match data to answer that question.`"
    ),
    responses={
        401: {"description": "Authentication required"},
        404: {"description": "Match not found"},
        422: {"description": "Invalid question payload"},
    },
)
async def ask_the_match(
    match_identifier: str,
    payload: AskMatchRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AskMatchResponse:
    if settings.endpoint_rate_limit_enabled:
        ask_limiter = getattr(request.app.state, "ask_rate_limiter", None)
        if ask_limiter is None:
            ask_limiter = SlidingWindowRateLimiter(
                getattr(request.app.state, "redis", None),
                namespace="ask_rate_limiter",
                max_requests=10,
                window_seconds=60,
            )
            request.app.state.ask_rate_limiter = ask_limiter
        if not await ask_limiter.allow(str(current_user.id)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many questions. Please wait a minute before asking again.",
                headers={"Retry-After": "60"},
            )
    qa_service = _get_match_qa_service(request)
    try:
        result = await qa_service.ask(
            session,
            match_identifier=match_identifier,
            question=payload.question,
        )
    except AskMatchNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        ) from None
    return AskMatchResponse(answer=result.answer)


@router.post(
    "/{match_identifier}/chat",
    response_model=ChatMessageRead,
    status_code=status.HTTP_201_CREATED,
    summary="Post a moderated fan chat message",
    description=(
        "Authenticates sender, sanitizes text, enforces a Redis-backed rolling rate limit "
        "of 5 messages per 10 seconds per user, runs AI moderation before persistence, "
        "rejects disallowed messages with HTTP 422, persists approved messages, and "
        "broadcasts a match-scoped `chat` event over Redis Pub/Sub and WebSocket."
    ),
    responses={
        401: {"description": "Authentication required"},
        404: {"description": "Match not found"},
        422: {"description": "Message blocked by moderation or invalid payload"},
        429: {"description": "Rate limit exceeded (max 5 messages per 10 seconds)"},
        503: {"description": "Moderation service temporarily unavailable (fail-closed)"},
    },
)
async def post_chat_message(
    match_identifier: str,
    payload: ChatMessageCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ChatMessageRead:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )

    rate_limiter = _get_chat_rate_limiter(request)
    if not await rate_limiter.allow(current_user.id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Maximum 5 messages per 10 seconds.",
            headers={"Retry-After": str(rate_limiter.window_seconds)},
        )

    moderation_service = _get_moderation_service(request)
    decision = await moderation_service.moderate_message(payload.text)
    if decision.status == "unavailable":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chat moderation is temporarily unavailable. Message was not posted.",
        )
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=decision.reason or "Message blocked by moderation policy.",
        )

    chat_message = ChatMessage(
        user_id=current_user.id,
        match_id=match.id,
        text=payload.text.strip(),
        moderation_status="approved",
    )
    session.add(chat_message)
    await session.flush()
    await session.refresh(chat_message)
    await session.commit()

    canonical_match_id = match.slug or str(match.id)
    chat_event = RealtimeChatEvent(
        message=ChatMessageEventPayload(
            id=chat_message.id,
            user_id=current_user.id,
            name=current_user.name,
            text=chat_message.text,
            created_at=chat_message.created_at,
        )
    )
    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        try:
            await redis.publish(
                CHAT_CHANNEL.format(match_identifier=canonical_match_id),
                chat_event.model_dump_json(),
            )
        except (RedisError, OSError):
            logger.warning(
                "Could not broadcast approved chat message %s over Redis",
                chat_message.id,
            )
    else:
        manager = getattr(request.app.state, "connection_manager", None)
        if manager is not None:
            await manager.publish_chat(canonical_match_id, chat_event)

    return ChatMessageRead.model_validate(chat_message)


@router.post(
    "/{match_identifier}/simulate",
    response_model=SimulateResponse,
    summary="Admin simulator control",
    description=(
        "Admin-only endpoint to safely control the match simulator without spawning "
        "a competing simulator process. Shares the distributed Redis leader lock with "
        "`python -m app.simulator.engine`. Clients cannot supply sequence numbers. "
        "Supported actions: `step` (default), `start`, `stop`, and `status`."
    ),
    responses={
        401: {"description": "Authentication required"},
        403: {"description": "Admin role required"},
        404: {"description": "Match not found"},
        409: {"description": "A simulator instance is already running for this match"},
        422: {"description": "Invalid payload (unknown fields such as `seq` are rejected)"},
    },
)
async def simulate_match(
    match_identifier: str,
    request: Request,
    payload: SimulateRequest = Body(default_factory=SimulateRequest),
    session: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
) -> SimulateResponse:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    if not match.slug:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Simulator control requires a match with a configured slug",
        )

    control = _get_simulator_control(request)
    try:
        return await control.execute(
            match_slug=match.slug,
            action=payload.action,
            admin_user=current_user,
        )
    except SimulatorAlreadyRunningError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None


@router.get(
    "/{match_identifier}/chat",
    response_model=list[ChatMessageRead],
)
async def list_chat_messages(
    match_identifier: str,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> list[ChatMessageRead]:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    messages = (
        await session.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.match_id == match.id,
                ChatMessage.moderation_status == "approved",
            )
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(limit)
        )
    ).all()
    return [ChatMessageRead.model_validate(msg) for msg in reversed(messages)]


@router.get(
    "/{match_identifier}/push/vapid-public-key",
    response_model=VapidPublicKeyResponse,
    summary="Get VAPID public key for wicket Web Push subscriptions",
)
async def get_vapid_public_key(match_identifier: str) -> VapidPublicKeyResponse:
    del match_identifier
    return VapidPublicKeyResponse(public_key=settings.vapid_public_key)


@router.post(
    "/{match_identifier}/push/subscribe",
    response_model=PushSubscriptionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Subscribe to wicket push notifications for a match",
)
async def subscribe_wicket_push(
    match_identifier: str,
    payload: PushSubscriptionCreate,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> PushSubscriptionRead:
    if settings.endpoint_rate_limit_enabled:
        push_limiter = getattr(request.app.state, "push_rate_limiter", None)
        if push_limiter is None:
            push_limiter = SlidingWindowRateLimiter(
                getattr(request.app.state, "redis", None),
                namespace="push_rate_limiter",
                max_requests=10,
                window_seconds=60,
            )
            request.app.state.push_rate_limiter = push_limiter
        if not await push_limiter.allow(get_client_ip(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many subscription requests. Please try again shortly.",
                headers={"Retry-After": "60"},
            )
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    subscription = await upsert_push_subscription(
        session,
        match_id=match.id,
        user_id=None,
        endpoint=payload.endpoint,
        p256dh=payload.keys.p256dh,
        auth=payload.keys.auth,
    )
    return PushSubscriptionRead.model_validate(subscription)


@router.delete(
    "/{match_identifier}/push/subscribe",
    summary="Unsubscribe from wicket push notifications for a match",
)
async def unsubscribe_wicket_push(
    match_identifier: str,
    payload: PushSubscriptionDelete,
    session: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    removed = await delete_push_subscription(
        session,
        match_id=match.id,
        endpoint=payload.endpoint,
    )
    return {"removed": removed}


def _get_innings_summary_service(request: Request) -> InningsSummaryService:
    service = getattr(request.app.state, "innings_summary_service", None)
    if service is None:
        service = InningsSummaryService(getattr(request.app.state, "ai_provider", None))
    return service


@router.get(
    "/{match_identifier}/summaries",
    response_model=list[InningsSummaryRead],
    summary="List verified AI innings summaries for completed innings",
)
async def list_innings_summaries(
    match_identifier: str,
    session: AsyncSession = Depends(get_db),
) -> list[InningsSummaryRead]:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    rows = (
        await session.scalars(
            select(InningsSummary)
            .where(InningsSummary.match_id == match.id)
            .order_by(
                InningsSummary.cycle_number.desc(),
                InningsSummary.innings_number.desc(),
            )
        )
    ).all()
    return [InningsSummaryRead.model_validate(row) for row in rows]


@router.post(
    "/{match_identifier}/summaries",
    response_model=list[InningsSummaryRead],
    summary="Generate and persist summaries for any completed innings (idempotent)",
)
async def generate_innings_summaries(
    match_identifier: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> list[InningsSummaryRead]:
    if settings.endpoint_rate_limit_enabled:
        summary_limiter = getattr(request.app.state, "summary_rate_limiter", None)
        if summary_limiter is None:
            summary_limiter = SlidingWindowRateLimiter(
                getattr(request.app.state, "redis", None),
                namespace="summary_rate_limiter",
                max_requests=3,
                window_seconds=60,
            )
            request.app.state.summary_rate_limiter = summary_limiter
        if not await summary_limiter.allow(get_client_ip(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many summary sync requests. Please wait a minute.",
                headers={"Retry-After": "60"},
            )
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    completed_innings = (
        await session.scalars(
            select(Innings)
            .where(
                Innings.match_id == match.id,
                Innings.status == "completed",
            )
            .order_by(Innings.cycle_number.asc(), Innings.innings_number.asc())
        )
    ).all()

    service = _get_innings_summary_service(request)
    for innings in completed_innings:
        await service.generate_and_store(session, innings=innings)

    rows = (
        await session.scalars(
            select(InningsSummary)
            .where(InningsSummary.match_id == match.id)
            .order_by(
                InningsSummary.cycle_number.desc(),
                InningsSummary.innings_number.desc(),
            )
        )
    ).all()
    return [InningsSummaryRead.model_validate(row) for row in rows]
