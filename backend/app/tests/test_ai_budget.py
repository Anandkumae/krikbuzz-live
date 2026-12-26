import pytest

from app.core.config import Settings
from app.services.ai.base_provider import AIProvider, AIProviderRateLimitError, AIResponse
from app.services.ai.budget import AIBudgetManager
from app.services.ai.commentary_service import BallCommentaryInput, CommentaryService


class CountingProvider(AIProvider):
    def __init__(self, responses: list[AIResponse | Exception] | None = None) -> None:
        self._responses = list(responses or [])
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "counting"

    async def generate_text(self, **kwargs) -> AIResponse:
        del kwargs
        self.calls += 1
        if self._responses:
            item = self._responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return AIResponse(text="Cracking boundary for 4!", model="mock", provider="counting")


def _ball(*, batter_runs: int = 0, is_wicket: bool = False) -> BallCommentaryInput:
    return BallCommentaryInput(
        batter="A. Rao",
        bowler="M. Patel",
        batter_runs=batter_runs,
        extras=0,
        total_runs=batter_runs,
        is_wicket=is_wicket,
        dismissal_type="bowled" if is_wicket else None,
        over_number=2,
        ball_number=3,
    )


@pytest.mark.asyncio
async def test_selective_key_event_gating_skips_routine_balls() -> None:
    provider = CountingProvider()
    cfg = Settings(
        jwt_secret="x" * 32,
        ai_commentary_only_key_events=True,
        ai_commentary_min_interval_seconds=0,
        ai_daily_budget=10,
        ai_commentary_daily_budget=5,
    )
    budget = AIBudgetManager(redis=None, config=cfg)
    service = CommentaryService(provider, budget=budget, max_retries=0)

    dot = await service.generate_commentary(_ball(batter_runs=0))
    single = await service.generate_commentary(_ball(batter_runs=1))
    two = await service.generate_commentary(_ball(batter_runs=2))
    assert provider.calls == 0
    assert dot.source == "fallback" and dot.error is None
    assert single.source == "fallback" and single.error is None
    assert two.source == "fallback" and two.error is None

    four = await service.generate_commentary(_ball(batter_runs=4))
    assert provider.calls == 1
    assert four.source == "ai"


@pytest.mark.asyncio
async def test_budget_pacing_and_daily_commentary_cap_reserve_interactive_quota() -> None:
    provider = CountingProvider()
    cfg = Settings(
        jwt_secret="x" * 32,
        ai_commentary_only_key_events=True,
        ai_commentary_min_interval_seconds=30.0,
        ai_daily_budget=10,
        ai_commentary_daily_budget=1,
    )
    budget = AIBudgetManager(redis=None, config=cfg)
    service = CommentaryService(provider, budget=budget, max_retries=0)

    first = await service.generate_commentary(_ball(batter_runs=4))
    assert first.source == "ai"
    assert provider.calls == 1

    # Second call blocked by daily commentary cap (preserving 9 calls for Ask/Moderation!)
    second = await service.generate_commentary(_ball(is_wicket=True))
    assert second.source == "fallback"
    assert provider.calls == 1
    assert second.error is not None
    assert "budget" in second.error.lower()

    snap = await budget.snapshot()
    assert snap["hits_today"] == 1
    assert snap["commentary_hits_today"] == 1
    assert snap["daily_budget"] == 10
    assert snap["commentary_daily_budget"] == 1


@pytest.mark.asyncio
async def test_exponential_backoff_escalates_on_consecutive_429s_and_resets_on_success() -> None:
    cfg = Settings(
        jwt_secret="x" * 32,
        ai_rate_limit_cooldown_seconds=60.0,
        ai_rate_limit_max_cooldown_seconds=1800.0,
    )
    budget = AIBudgetManager(redis=None, config=cfg)

    cd1 = budget.record_rate_limit()
    cd2 = budget.record_rate_limit()
    cd3 = budget.record_rate_limit()
    cd4 = budget.record_rate_limit()
    assert (cd1, cd2, cd3, cd4) == (60.0, 180.0, 540.0, 1620.0)

    cd5 = budget.record_rate_limit()
    assert cd5 == 1800.0  # capped

    budget.record_success()
    snap = await budget.snapshot()
    assert snap["consecutive_429s"] == 0
    assert snap["cooldown_remaining_seconds"] == 0
