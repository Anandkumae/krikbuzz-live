import asyncio
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, settings
from app.schemas.live_cricket import (
    LiveCricketFeedResponse,
    LiveCricketMatch,
    LiveCricketQuota,
)

logger = logging.getLogger(__name__)

CACHE_KEY = "krikbuzz:cricapi:cricscore:cache"
HITS_KEY_PREFIX = "krikbuzz:cricapi:hits:"
HITS_KEY_TTL_SECONDS = 48 * 3600

RawFetcher = Callable[[str, float], Awaitable[dict[str, Any]]]

_PRIORITY_TEAMS = (
    "india",
    "sri lanka",
    "australia",
    "england",
    "pakistan",
    "south africa",
    "new zealand",
    "west indies",
)


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _hits_key(day: str) -> str:
    return f"{HITS_KEY_PREFIX}{day}"


def _default_fetch_sync(url: str, timeout_seconds: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "KrikbuzzLive/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        return json.loads(resp.read().decode("utf-8"))


async def default_http_fetcher(url: str, timeout_seconds: float) -> dict[str, Any]:
    return await asyncio.to_thread(_default_fetch_sync, url, timeout_seconds)


def _normalize_match_state(raw: object) -> Literal["live", "fixture", "result"]:
    value = str(raw or "").strip().lower()
    if value == "live":
        return "live"
    if value == "result":
        return "result"
    return "fixture"


def _priority_rank(match: LiveCricketMatch) -> tuple[int, int, str]:
    state_order = {"live": 0, "fixture": 1, "result": 2}[match.match_state]
    combined = f"{match.team_1} {match.team_2} {match.series}".lower()
    is_ind_sl = "india" in combined and "sri lanka" in combined
    is_major_intl = any(team in combined for team in _PRIORITY_TEAMS) and (
        "women" not in combined or match.match_state == "live"
    )
    # Soft ball / minor leagues sink below international fixtures
    if "softball" in combined:
        priority = 3
    elif is_ind_sl:
        priority = 0
    elif is_major_intl:
        priority = 1
    else:
        priority = 2
    return (state_order, priority, match.date_time_gmt or "")


def _safe_https_url(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    return cleaned


def parse_cricscore_matches(payload: dict[str, Any]) -> list[LiveCricketMatch]:
    raw_items = payload.get("data")
    if not isinstance(raw_items, list):
        return []

    parsed: list[LiveCricketMatch] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        match_id = str(item.get("id") or "").strip()
        if not match_id:
            continue
        t1 = str(item.get("t1") or "").strip()
        t2 = str(item.get("t2") or "").strip()
        if not t1 and not t2:
            continue
        t1_img = item.get("t1img")
        t2_img = item.get("t2img")
        parsed.append(
            LiveCricketMatch(
                id=match_id,
                series=str(item.get("series") or "International Cricket").strip(),
                match_type=str(item.get("matchType") or "t20").strip().lower(),
                match_state=_normalize_match_state(item.get("ms")),
                status=str(item.get("status") or "").strip(),
                team_1=t1,
                team_2=t2,
                team_1_score=str(item.get("t1s") or "").strip(),
                team_2_score=str(item.get("t2s") or "").strip(),
                team_1_img=_safe_https_url(t1_img),
                team_2_img=_safe_https_url(t2_img),
                date_time_gmt=(
                    str(item.get("dateTimeGMT"))
                    if item.get("dateTimeGMT")
                    else None
                ),
            )
        )

    parsed.sort(key=_priority_rank)
    return parsed


class LiveCricketService:
    """Quota-guarded CricAPI (`cricScore`) client using 1 hit per full refresh.

    Protections:
    - Single-flight asyncio.Lock so concurrent requests share 1 upstream hit.
    - Redis-persisted snapshot cache (last-known data survives restarts/outages).
    - Redis-persisted daily hit counter synced with CricAPI's `info.hitsToday`.
    - Hard daily safety cap (`CRICKET_API_DAILY_LIMIT`, default 80 / 100 free hits).
    - Cooldown gate on explicit manual syncs (`CRICKET_API_SYNC_COOLDOWN_SECONDS`).
    """

    def __init__(
        self,
        redis: Redis | None = None,
        *,
        config: Settings | None = None,
        fetcher: RawFetcher | None = None,
    ) -> None:
        self.redis = redis
        self.config = config or settings
        self.fetcher: RawFetcher = fetcher or default_http_fetcher
        self._lock = asyncio.Lock()
        self._memory_cache: dict[str, Any] | None = None
        self._memory_hits: dict[str, int] = {}

    @property
    def _api_key(self) -> str:
        secret = self.config.cricket_api_key
        return secret.get_secret_value().strip() if secret is not None else ""

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def _read_cache(self) -> dict[str, Any] | None:
        if self.redis is not None:
            try:
                raw = await self.redis.get(CACHE_KEY)
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        self._memory_cache = data
                        return data
            except (RedisError, OSError, json.JSONDecodeError):
                logger.warning("Could not read CricAPI cache from Redis")
        return self._memory_cache

    async def _write_cache(self, entry: dict[str, Any]) -> None:
        self._memory_cache = entry
        if self.redis is not None:
            try:
                await self.redis.set(CACHE_KEY, json.dumps(entry))
            except (RedisError, OSError):
                logger.warning("Could not persist CricAPI cache in Redis")

    async def _get_hits_today(self) -> int:
        day = _today_utc()
        mem = self._memory_hits.get(day, 0)
        if self.redis is not None:
            try:
                raw = await self.redis.get(_hits_key(day))
                if raw is not None:
                    return max(mem, int(raw))
            except (RedisError, OSError, ValueError):
                pass
        return mem

    async def _record_hits(self, authoritative_hits: int | None = None) -> int:
        day = _today_utc()
        current = await self._get_hits_today()
        new_value = (
            max(current + 1, authoritative_hits)
            if authoritative_hits is not None
            else current + 1
        )
        self._memory_hits[day] = new_value
        if self.redis is not None:
            try:
                await self.redis.set(
                    _hits_key(day), str(new_value), ex=HITS_KEY_TTL_SECONDS
                )
            except (RedisError, OSError):
                pass
        return new_value

    def _build_quota(
        self,
        *,
        hits_today: int,
        hits_limit: int = 100,
        fetched_at: datetime | None = None,
    ) -> LiveCricketQuota:
        daily_limit = self.config.cricket_api_daily_limit
        remaining = max(0, daily_limit - hits_today)
        next_sync_at = (
            fetched_at + timedelta(seconds=self.config.cricket_api_sync_cooldown_seconds)
            if fetched_at is not None
            else None
        )
        return LiveCricketQuota(
            configured=self.configured,
            hits_today=hits_today,
            daily_limit=daily_limit,
            hits_limit=hits_limit,
            remaining_safe_hits=remaining,
            cache_ttl_seconds=self.config.cricket_api_cache_ttl_seconds,
            cooldown_seconds=self.config.cricket_api_sync_cooldown_seconds,
            quota_exhausted=hits_today >= daily_limit,
            next_sync_at=next_sync_at,
        )

    def _parse_fetched_at(self, cache: dict[str, Any] | None) -> datetime | None:
        if not cache:
            return None
        raw = cache.get("fetched_at")
        if not isinstance(raw, str):
            return None
        try:
            dt = datetime.fromisoformat(raw)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    async def get_quota(self) -> LiveCricketQuota:
        cache = await self._read_cache()
        hits_today = await self._get_hits_today()
        hits_limit = int((cache or {}).get("hits_limit") or 100)
        return self._build_quota(
            hits_today=hits_today,
            hits_limit=hits_limit,
            fetched_at=self._parse_fetched_at(cache),
        )

    def _response_from_cache(
        self,
        cache: dict[str, Any] | None,
        *,
        hits_today: int,
        from_cache: bool,
        is_stale: bool,
        message: str | None = None,
    ) -> LiveCricketFeedResponse:
        fetched_at = self._parse_fetched_at(cache)
        hits_limit = int((cache or {}).get("hits_limit") or 100)
        raw_matches = (cache or {}).get("matches") or []
        matches = [
            LiveCricketMatch.model_validate(item) for item in raw_matches
        ]
        return LiveCricketFeedResponse(
            matches=matches,
            quota=self._build_quota(
                hits_today=hits_today,
                hits_limit=hits_limit,
                fetched_at=fetched_at,
            ),
            fetched_at=fetched_at,
            from_cache=from_cache,
            is_stale=is_stale,
            message=message,
        )

    async def get_matches(
        self,
        *,
        force_sync: bool = False,
        include_finished: bool = False,
        limit: int = 12,
    ) -> LiveCricketFeedResponse:
        """Return live/upcoming real cricket matches with strict quota protection.

        - Normal GET (`force_sync=False`): returns cached data immediately if present
          (0 hits on page loads/refreshes!). Fetches once ONLY when cache is empty.
        - Manual sync (`force_sync=True`): fetches 1 hit only if outside cooldown and
          below `cricket_api_daily_limit`.
        """
        async with self._lock:
            cache = await self._read_cache()
            hits_today = await self._get_hits_today()
            now = datetime.now(timezone.utc)
            fetched_at = self._parse_fetched_at(cache)
            age_seconds = (
                (now - fetched_at).total_seconds()
                if fetched_at is not None
                else float("inf")
            )

            ttl = self.config.cricket_api_cache_ttl_seconds
            cooldown = self.config.cricket_api_sync_cooldown_seconds

            should_fetch = False
            skip_message: str | None = None

            if not self.configured:
                skip_message = "Live cricket API key is not configured."
            elif cache is None:
                if hits_today < self.config.cricket_api_daily_limit:
                    should_fetch = True
                else:
                    skip_message = (
                        f"Daily safe limit ({self.config.cricket_api_daily_limit} hits) reached."
                    )
            elif force_sync:
                if age_seconds < cooldown:
                    wait_sec = max(1, int(cooldown - age_seconds))
                    skip_message = f"Cached data is fresh. Next sync available in {wait_sec}s (saving API hits)."
                elif hits_today >= self.config.cricket_api_daily_limit:
                    skip_message = (
                        f"Daily safe limit ({self.config.cricket_api_daily_limit} hits) reached; showing last cached scores."
                    )
                else:
                    should_fetch = True
            else:
                # Normal read: serve cache while fresh; auto-refresh once TTL expires (if under daily cap)
                if age_seconds >= ttl:
                    if hits_today < self.config.cricket_api_daily_limit:
                        should_fetch = True
                    else:
                        skip_message = (
                            f"Daily safe limit ({self.config.cricket_api_daily_limit} hits) reached; showing last cached scores."
                        )

            if not should_fetch:
                result = self._response_from_cache(
                    cache,
                    hits_today=hits_today,
                    from_cache=True,
                    is_stale=cache is not None and age_seconds >= ttl,
                    message=skip_message,
                )
            else:
                result = await self._fetch_and_cache(cache, hits_today)

        filtered = result.matches
        if not include_finished:
            active = [m for m in filtered if m.match_state != "result"]
            filtered = active if active else filtered
        return result.model_copy(update={"matches": filtered[:limit]})

    async def _fetch_and_cache(
        self,
        previous_cache: dict[str, Any] | None,
        hits_today: int,
    ) -> LiveCricketFeedResponse:
        query = urllib.parse.urlencode({"apikey": self._api_key})
        base = self.config.cricket_api_base_url.rstrip("/")
        url = f"{base}/cricScore?{query}"

        try:
            payload = await self.fetcher(url, self.config.cricket_api_timeout_seconds)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            logger.warning("CricAPI request failed: %s", type(exc).__name__)
            return self._response_from_cache(
                previous_cache,
                hits_today=hits_today,
                from_cache=True,
                is_stale=True,
                message="Could not reach CricAPI; showing last cached scores.",
            )

        info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
        remote_hits = info.get("hitsToday")
        remote_limit = info.get("hitsLimit")
        auth_hits = int(remote_hits) if isinstance(remote_hits, (int, float)) else None
        hits_limit = int(remote_limit) if isinstance(remote_limit, (int, float)) else 100
        updated_hits = await self._record_hits(auth_hits)

        if payload.get("status") != "success":
            reason = str(payload.get("reason") or "CricAPI returned an error status.")
            logger.warning("CricAPI non-success status: %s", reason)
            return self._response_from_cache(
                previous_cache,
                hits_today=updated_hits,
                from_cache=True,
                is_stale=True,
                message=reason,
            )

        matches = parse_cricscore_matches(payload)
        fetched_at = datetime.now(timezone.utc)
        entry = {
            "fetched_at": fetched_at.isoformat(),
            "hits_limit": hits_limit,
            "matches": [m.model_dump() for m in matches],
        }
        await self._write_cache(entry)
        logger.info(
            "Synced %d matches from CricAPI (hits_today=%d/%d safe)",
            len(matches),
            updated_hits,
            self.config.cricket_api_daily_limit,
        )
        return self._response_from_cache(
            entry,
            hits_today=updated_hits,
            from_cache=False,
            is_stale=False,
            message=None,
        )
