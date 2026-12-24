import pytest

from app.core.config import Settings
from app.services.live_cricket import LiveCricketService


def _sample_payload(*, hits_today: int = 2) -> dict:
    return {
        "status": "success",
        "info": {"hitsToday": hits_today, "hitsLimit": 100},
        "data": [
            {
                "id": "softball-1",
                "dateTimeGMT": "2026-12-24T15:30:00",
                "matchType": "t20",
                "status": "Toss",
                "ms": "live",
                "t1": "Alpha Strikers",
                "t2": "Beta Royals",
                "t1s": "80/2 (6)",
                "t2s": "",
                "series": "Softball Cricket League 2026",
            },
            {
                "id": "ind-sl-2",
                "dateTimeGMT": "2026-12-24T13:30:00",
                "matchType": "t20",
                "status": "Sri Lanka need 127 runs in 71 balls",
                "ms": "live",
                "t1": "India [IND]",
                "t2": "Sri Lanka [SL]",
                "t1s": "191/8 (20)",
                "t2s": "65/4 (8.1)",
                "series": "Sri Lanka tour of India, 2026",
            },
            {
                "id": "finished-1",
                "dateTimeGMT": "2026-12-21T06:30:00",
                "matchType": "t20",
                "status": "Thailand won by 20 runs",
                "ms": "result",
                "t1": "Thailand",
                "t2": "Philippines",
                "t1s": "152/7 (20)",
                "t2s": "132/8 (20)",
                "series": "Thailand T20I Tri-Series",
            },
        ],
    }


@pytest.mark.asyncio
async def test_live_cricket_caches_and_prioritizes_india_vs_sri_lanka() -> None:
    calls = 0

    async def fake_fetcher(url: str, timeout: float) -> dict:
        nonlocal calls
        del timeout
        assert "cricScore" in url
        calls += 1
        return _sample_payload(hits_today=3)

    cfg = Settings(
        jwt_secret="x" * 32,
        cricket_api_key="test-key",
        cricket_api_daily_limit=80,
        cricket_api_cache_ttl_seconds=300,
        cricket_api_sync_cooldown_seconds=120,
    )
    service = LiveCricketService(redis=None, config=cfg, fetcher=fake_fetcher)

    # First read populates cache (1 hit) and puts live IND vs SL first
    first = await service.get_matches(force_sync=False)
    assert calls == 1
    assert first.from_cache is False
    assert first.quota.hits_today == 3
    assert first.quota.remaining_safe_hits == 77
    assert first.matches[0].id == "ind-sl-2"
    assert first.matches[0].team_1_score == "191/8 (20)"
    assert first.matches[0].team_2_score == "65/4 (8.1)"
    # Finished matches excluded by default
    assert all(m.id != "finished-1" for m in first.matches)

    # Subsequent reads consume 0 API hits
    second = await service.get_matches(force_sync=False)
    assert calls == 1
    assert second.from_cache is True

    # Rapid manual sync inside cooldown consumes 0 API hits
    cooled = await service.get_matches(force_sync=True)
    assert calls == 1
    assert cooled.from_cache is True
    assert cooled.message is not None
    assert "cooldown" in cooled.message.lower() or "fresh" in cooled.message.lower()


@pytest.mark.asyncio
async def test_live_cricket_enforces_daily_safe_limit() -> None:
    calls = 0

    async def fake_fetcher(url: str, timeout: float) -> dict:
        nonlocal calls
        del url, timeout
        calls += 1
        return _sample_payload(hits_today=80)

    cfg = Settings(
        jwt_secret="x" * 32,
        cricket_api_key="test-key",
        cricket_api_daily_limit=80,
        cricket_api_cache_ttl_seconds=60,
        cricket_api_sync_cooldown_seconds=30,
    )
    service = LiveCricketService(redis=None, config=cfg, fetcher=fake_fetcher)

    first = await service.get_matches(force_sync=False)
    assert calls == 1
    assert first.quota.quota_exhausted is True
    assert first.quota.remaining_safe_hits == 0

    blocked = await service.get_matches(force_sync=True)
    assert calls == 1
    assert blocked.from_cache is True
    assert blocked.quota.quota_exhausted is True
    assert blocked.matches[0].id == "ind-sl-2"


@pytest.mark.asyncio
async def test_live_cricket_handles_unconfigured_key_gracefully() -> None:
    cfg = Settings(jwt_secret="x" * 32, cricket_api_key=None)
    service = LiveCricketService(redis=None, config=cfg)

    resp = await service.get_matches()
    assert resp.matches == []
    assert resp.quota.configured is False
    assert resp.quota.hits_today == 0
