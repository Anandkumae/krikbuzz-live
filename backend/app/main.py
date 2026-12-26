import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.core.config import settings
from app.core.database import (
    AsyncSessionLocal,
    engine,
    validate_database_connection,
)
from app.realtime.manager import ConnectionManager
from app.realtime.redis_transport import (
    LEADERBOARD_OUTBOX_LOCK_KEY,
    OUTBOX_LOCK_KEY,
    BallOutboxRelay,
    LeaderboardOutboxRelay,
    RedisEventSubscriber,
)
from app.routers.auth import router as auth_router
from app.routers.live_cricket import router as live_cricket_router
from app.routers.matches import router as matches_router
from app.routers.websockets import router as websocket_router
from app.schemas.health import HealthResponse
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderConfigurationError,
    get_ai_provider,
)
from app.services.ai.budget import AIBudgetManager
from app.services.ai.commentary_service import CommentaryService, CommentaryWorker
from app.services.ai.innings_summary_service import InningsSummaryService
from app.services.ai.match_qa_service import MatchQAService
from app.services.ai.moderation_service import ChatRateLimiter, ModerationService
from app.services.live_cricket import LiveCricketService
from app.services.matches import ensure_demo_match, get_match_by_identifier
from app.services.notifications import WicketNotificationService
from app.services.simulator_control import SimulatorControlService
from app.simulator.engine import Simulator, run_locked_loop
from app.simulator.lock import (
    RedisLeaderLock,
    SimulatorAlreadyRunningError,
    SimulatorLockLostError,
)
from app.services.matches import DEMO_MATCH_SLUG

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Configured CORS origins: %s", settings.cors_origin_list)
    await validate_database_connection()
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await ensure_demo_match(session)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    stop_event = asyncio.Event()
    manager = ConnectionManager()
    ai_provider: AIProvider | None = None
    try:
        ai_provider = get_ai_provider(settings)
    except AIProviderConfigurationError as exc:
        logger.warning("AI provider unavailable at startup: %s", exc)

    ai_budget = AIBudgetManager(redis)
    commentary_service = CommentaryService(ai_provider, budget=ai_budget)
    match_qa_service = MatchQAService(
        ai_provider, timeout_seconds=settings.ai_timeout_seconds
    )
    innings_summary_service = InningsSummaryService(
        ai_provider, timeout_seconds=settings.ai_timeout_seconds
    )
    moderation_service = ModerationService(
        ai_provider, timeout_seconds=settings.ai_timeout_seconds
    )
    wicket_notifier = WicketNotificationService(AsyncSessionLocal)

    async def _handle_wicket_event(event) -> None:
        try:
            async with AsyncSessionLocal() as session:
                match = await get_match_by_identifier(session, event.match_id)
                if match is None:
                    return
                match_uuid = match.id
            await wicket_notifier.notify_wicket(match_uuid=match_uuid, event=event)
        except Exception:
            logger.warning("Async wicket notification dispatch failed for seq=%s", event.seq)

    chat_rate_limiter = ChatRateLimiter(redis)
    live_cricket_service = LiveCricketService(redis)
    simulator_control = SimulatorControlService(
        redis,
        session_factory=AsyncSessionLocal,
    )

    app.state.redis = redis
    app.state.connection_manager = manager
    app.state.ai_provider = ai_provider
    app.state.ai_budget = ai_budget
    app.state.commentary_service = commentary_service
    app.state.match_qa_service = match_qa_service
    app.state.innings_summary_service = innings_summary_service
    app.state.moderation_service = moderation_service
    app.state.wicket_notifier = wicket_notifier
    app.state.chat_rate_limiter = chat_rate_limiter
    app.state.live_cricket_service = live_cricket_service
    app.state.simulator_control = simulator_control

    tasks = [
        asyncio.create_task(
            RedisEventSubscriber(
                redis, manager, on_wicket=_handle_wicket_event
            ).run_forever(stop_event)
        ),
        asyncio.create_task(
            BallOutboxRelay(
                redis,
                AsyncSessionLocal,
                lock=RedisLeaderLock(
                    redis,
                    key=OUTBOX_LOCK_KEY,
                    ttl_seconds=settings.outbox_lock_ttl_seconds,
                ),
            ).run_forever(stop_event)
        ),
        asyncio.create_task(
            LeaderboardOutboxRelay(
                redis,
                AsyncSessionLocal,
                lock=RedisLeaderLock(
                    redis,
                    key=LEADERBOARD_OUTBOX_LOCK_KEY,
                    ttl_seconds=settings.outbox_lock_ttl_seconds,
                ),
            ).run_forever(stop_event)
        ),
        asyncio.create_task(
            manager.run_database_catchup(stop_event, AsyncSessionLocal)
        ),
    ]
    if settings.ai_commentary_worker_enabled:
        tasks.append(
            asyncio.create_task(
                CommentaryWorker(
                    AsyncSessionLocal,
                    commentary_service,
                    publisher=redis,
                ).run_forever(stop_event)
            )
        )
    if settings.simulator_auto_start:
        async def _auto_simulator() -> None:
            sim = Simulator(session_factory=AsyncSessionLocal)
            while not stop_event.is_set():
                lock = RedisLeaderLock(
                    redis,
                    key=f"krikbuzz:simulator:{DEMO_MATCH_SLUG}:leader",
                    ttl_seconds=settings.simulator_lock_ttl_seconds,
                )
                try:
                    await run_locked_loop(
                        stop_event,
                        sim.tick_once,
                        lock,
                        interval_seconds=settings.simulator_interval_seconds,
                    )
                    return
                except SimulatorAlreadyRunningError:
                    logger.debug(
                        "Auto-simulator waiting: another instance holds the Redis lock"
                    )
                except SimulatorLockLostError:
                    logger.warning(
                        "Auto-simulator lost its Redis lock; retrying shortly"
                    )
                except asyncio.CancelledError:
                    return
                except Exception:
                    logger.exception("Auto-simulator error; retrying shortly")
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                except TimeoutError:
                    pass

        tasks.append(asyncio.create_task(_auto_simulator()))
    try:
        yield
    finally:
        await simulator_control.shutdown()
        stop_event.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if ai_provider is not None:
            await ai_provider.aclose()
        await redis.aclose()
        await engine.dispose()


app = FastAPI(
    title="Krikbuzz Live API",
    description=(
        "Real-time cricket match centre API featuring JWT authentication, replayable "
        "WebSockets (`WS /ws?matchId={id}&since={seq}`), over-by-over predictions and "
        "leaderboard, Redis rate-limited and AI-moderated fan chat, grounded Ask the Match "
        "Q&A, asynchronous AI ball commentary, and Redis-locked admin simulator control."
    ),
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), geolocation=(), payment=(), usb=()"
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if settings.auth_cookie_secure:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )
app.include_router(auth_router)
app.include_router(live_cricket_router)
app.include_router(matches_router)
app.include_router(websocket_router)


@app.get("/api/health")
async def health() -> HealthResponse:
    return {"status": "ok"}
