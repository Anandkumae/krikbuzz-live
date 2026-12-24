from fastapi import APIRouter, Query, Request

from app.schemas.live_cricket import LiveCricketFeedResponse, LiveCricketQuota
from app.services.live_cricket import LiveCricketService

router = APIRouter(prefix="/api/live-cricket", tags=["live-cricket"])


def _get_service(request: Request) -> LiveCricketService:
    service = getattr(request.app.state, "live_cricket_service", None)
    if service is None:
        service = LiveCricketService(getattr(request.app.state, "redis", None))
        request.app.state.live_cricket_service = service
    return service


@router.get(
    "/matches",
    response_model=LiveCricketFeedResponse,
    summary="Get cached real-world live and upcoming cricket matches (CricAPI)",
    description=(
        "Serves cached CricAPI `cricScore` data so page loads and multiple users "
        "consume **0 API hits**. Performs 1 upstream call only when the cache is empty "
        "and the daily safe budget has remaining hits."
    ),
)
async def list_live_cricket_matches(
    request: Request,
    include_finished: bool = Query(default=False),
    limit: int = Query(default=12, ge=1, le=50),
) -> LiveCricketFeedResponse:
    return await _get_service(request).get_matches(
        force_sync=False,
        include_finished=include_finished,
        limit=limit,
    )


@router.post(
    "/sync",
    response_model=LiveCricketFeedResponse,
    summary="Refresh real-world cricket scores (1 CricAPI hit, cooldown-protected)",
    description=(
        "Fetches fresh scores from CricAPI using a single `/cricScore` request. "
        "Protected by `CRICKET_API_SYNC_COOLDOWN_SECONDS` and `CRICKET_API_DAILY_LIMIT` "
        "so the 100 hits/day free tier is never exhausted accidentally."
    ),
)
async def sync_live_cricket_matches(
    request: Request,
    include_finished: bool = Query(default=False),
    limit: int = Query(default=12, ge=1, le=50),
) -> LiveCricketFeedResponse:
    return await _get_service(request).get_matches(
        force_sync=True,
        include_finished=include_finished,
        limit=limit,
    )


@router.get(
    "/quota",
    response_model=LiveCricketQuota,
    summary="Check daily CricAPI free-tier usage (0 API hits)",
)
async def get_live_cricket_quota(request: Request) -> LiveCricketQuota:
    return await _get_service(request).get_quota()
