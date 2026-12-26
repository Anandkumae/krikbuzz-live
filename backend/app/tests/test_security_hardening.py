import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.core.database import engine
from app.core.rate_limit import SlidingWindowRateLimiter
from app.main import app
from app.routers.auth import _cookie_params
from app.schemas.bonus import PushSubscriptionCreate, PushSubscriptionKeys
from app.services.live_cricket import parse_cricscore_matches


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://fcm.googleapis.com/fcm/send/abc",
        "https://localhost/push",
        "https://127.0.0.1/push",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://192.168.1.10/router",
        "https://service.internal/hook",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_push_subscription_blocks_ssrf_urls(bad_url: str) -> None:
    with pytest.raises(ValidationError):
        PushSubscriptionCreate(
            endpoint=bad_url,
            keys=PushSubscriptionKeys(p256dh="abc", auth="xyz"),
        )


def test_push_subscription_allows_valid_https_endpoint() -> None:
    sub = PushSubscriptionCreate(
        endpoint="https://fcm.googleapis.com/fcm/send/example-token",
        keys=PushSubscriptionKeys(p256dh="abc", auth="xyz"),
    )
    assert sub.endpoint.startswith("https://")


def test_live_cricket_strips_unsafe_image_urls() -> None:
    payload = {
        "data": [
            {
                "id": "m1",
                "ms": "live",
                "t1": "India",
                "t2": "Sri Lanka",
                "t1img": "javascript:alert(1)",
                "t2img": "http://insecure.example.com/flag.png",
            },
            {
                "id": "m2",
                "ms": "live",
                "t1": "Australia",
                "t2": "England",
                "t1img": "https://g.cricapi.com/iapi/aus.webp",
                "t2img": "https://g.cricapi.com/iapi/eng.webp",
            },
        ]
    }
    matches = {m.id: m for m in parse_cricscore_matches(payload)}
    assert matches["m1"].team_1_img is None
    assert matches["m1"].team_2_img is None
    assert matches["m2"].team_1_img == "https://g.cricapi.com/iapi/aus.webp"
    assert matches["m2"].team_2_img == "https://g.cricapi.com/iapi/eng.webp"


def test_samesite_none_always_forces_secure_cookie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_cookie_samesite", "none")
    monkeypatch.setattr(settings, "auth_cookie_secure", False)
    samesite, secure = _cookie_params()
    assert samesite == "none"
    assert secure is True


def test_cors_origin_list_strips_quotes_whitespace_and_slashes() -> None:
    cfg = Settings(
        jwt_secret="x" * 32,
        cors_origins=' "https://krikbuzz-live-ashy-ten.vercel.app/", \'http://localhost:3000/\' , ',
    )
    assert cfg.cors_origin_list == [
        "https://krikbuzz-live-ashy-ten.vercel.app",
        "http://localhost:3000",
    ]


@pytest.mark.asyncio
async def test_sliding_window_rate_limiter_enforces_cap() -> None:
    limiter = SlidingWindowRateLimiter(
        redis=None, namespace="test-sec", max_requests=3, window_seconds=60
    )
    assert await limiter.allow("client-1") is True
    assert await limiter.allow("client-1") is True
    assert await limiter.allow("client-1") is True
    assert await limiter.allow("client-1") is False
    # Independent client unaffected
    assert await limiter.allow("client-2") is True


@pytest.mark.asyncio
async def test_security_headers_and_hsts_when_secure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_cookie_secure", True)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "camera=()" in (resp.headers.get("permissions-policy") or "")
    assert resp.headers.get("cross-origin-opener-policy") == "same-origin"
    assert "max-age=31536000" in (resp.headers.get("strict-transport-security") or "")


@pytest.mark.asyncio
async def test_login_rate_limit_blocks_brute_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "endpoint_rate_limit_enabled", True)
    app.state.login_rate_limiter = SlidingWindowRateLimiter(
        redis=None, namespace="login_test", max_requests=3, window_seconds=60
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            for _ in range(3):
                r = await client.post(
                    "/api/auth/login",
                    json={"email": "nobody@example.com", "password": "wrong-password"},
                )
                assert r.status_code == 401
            blocked = await client.post(
                "/api/auth/login",
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            assert blocked.status_code == 429
            assert blocked.headers.get("retry-after") == "60"
    finally:
        if hasattr(app.state, "login_rate_limiter"):
            delattr(app.state, "login_rate_limiter")
        await engine.dispose()
