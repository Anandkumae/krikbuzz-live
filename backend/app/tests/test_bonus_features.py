import asyncio
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from app.core.database import AsyncSessionLocal, engine
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.innings_summary import InningsSummary
from app.models.match import Match
from app.models.push_subscription import PushSubscription
from app.schemas.realtime import RealtimeBallEvent
from app.services.ai.base_provider import AIProvider, AIProviderError, AIResponse
from app.services.ai.innings_summary_service import InningsSummaryService
from app.services.notifications import WicketNotificationService
from app.services.scoring import persist_delivery
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.teams import TEAM_A, TEAM_B


class RecordingPushTransport:
    def __init__(self, *, fail_endpoint: str | None = None) -> None:
        self.fail_endpoint = fail_endpoint
        self.sent: list[tuple[str, dict[str, object]]] = []

    async def send(
        self,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        payload: dict[str, object],
    ) -> bool:
        del p256dh, auth
        if self.fail_endpoint and endpoint == self.fail_endpoint:
            raise RuntimeError("Simulated Web Push failure")
        self.sent.append((endpoint, payload))
        return True


class MockSummaryProvider(AIProvider):
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls = 0

    @property
    def provider_name(self) -> str:
        return "mock-summary"

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        max_output_tokens: int = 300,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return AIResponse(text=self.reply, model="mock-gemini", provider="mock-summary")


async def _cleanup_match(match_id) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(BallOutbox).where(BallOutbox.match_id == match_id)
            )
            await session.execute(delete(Ball).where(Ball.match_id == match_id))
            await session.execute(delete(Innings).where(Innings.match_id == match_id))
            await session.execute(delete(Match).where(Match.id == match_id))


@pytest.mark.asyncio
async def test_wicket_push_subscribe_deduplicate_failure_and_unsubscribe() -> None:
    slug = f"push-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Push Notification Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            session.add(match)
            await session.flush()
            match_id = match.id

    ep_ok = f"https://push.example.com/ok-{uuid4()}"
    ep_fail = f"https://push.example.com/fail-{uuid4()}"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            # VAPID public key endpoint responds cleanly
            vapid_resp = await client.get(f"/api/matches/{slug}/push/vapid-public-key")
            assert vapid_resp.status_code == 200
            assert "public_key" in vapid_resp.json()

            # Subscribe two endpoints (idempotent upsert)
            for ep in (ep_ok, ep_fail, ep_ok):
                resp = await client.post(
                    f"/api/matches/{slug}/push/subscribe",
                    json={
                        "endpoint": ep,
                        "keys": {"p256dh": "key-p256dh", "auth": "key-auth"},
                    },
                )
                assert resp.status_code == 201

            async with AsyncSessionLocal() as session:
                sub_count = await session.scalar(
                    select(func.count(PushSubscription.id)).where(
                        PushSubscription.match_id == match_id
                    )
                )
                assert sub_count == 2

            transport = RecordingPushTransport(fail_endpoint=ep_fail)
            notifier = WicketNotificationService(AsyncSessionLocal, transport=transport)

            # Non-wicket ball sends nothing
            non_wicket = RealtimeBallEvent(
                seq=1,
                match_id=slug,
                innings=1,
                over=1,
                ball=1,
                runs=4,
                wicket=False,
                timestamp=datetime.now(timezone.utc),
            )
            res0 = await notifier.notify_wicket(match_uuid=match_id, event=non_wicket)
            assert res0 == {"claimed": 0, "sent": 0, "failed": 0}
            assert transport.sent == []

            # Concurrent duplicate wicket deliveries notify each subscription STRICTLY ONCE
            wicket_event = RealtimeBallEvent(
                seq=2,
                match_id=slug,
                innings=1,
                over=1,
                ball=2,
                runs=0,
                wicket=True,
                timestamp=datetime.now(timezone.utc),
            )
            results = await asyncio.gather(
                notifier.notify_wicket(match_uuid=match_id, event=wicket_event),
                notifier.notify_wicket(match_uuid=match_id, event=wicket_event),
            )
            assert sum(r["sent"] for r in results) == 1
            assert sum(r["failed"] for r in results) == 1
            assert len(transport.sent) == 1
            assert transport.sent[0][0] == ep_ok
            assert transport.sent[0][1]["seq"] == 2

            # Unsubscribe removes endpoint
            del_resp = await client.request(
                "DELETE",
                f"/api/matches/{slug}/push/subscribe",
                json={"endpoint": ep_ok},
            )
            assert del_resp.status_code == 200
            assert del_resp.json() == {"removed": True}
    finally:
        await _cleanup_match(match_id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_innings_summary_ai_grounded_hallucination_fallback_and_idempotency() -> None:
    slug = f"summary-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match = Match(
                slug=slug,
                name="Summary Match",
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
                status="completed",
            )
            session.add(innings)
            await session.flush()
            await persist_delivery(
                session,
                match_id=match.id,
                innings=innings,
                batter="A. Rao",
                bowler="M. Patel",
                outcome=DeliveryOutcome(4, 0, None, True, False, None, False),
                legal_balls_before=0,
            )
            await persist_delivery(
                session,
                match_id=match.id,
                innings=innings,
                batter="A. Rao",
                bowler="M. Patel",
                outcome=DeliveryOutcome(0, 0, None, True, True, "bowled", False),
                legal_balls_before=1,
            )
            match_id = match.id
            innings_id = innings.id

    try:
        # 1. Valid grounded AI response (uses only verified numbers: 4, 1, 0.2, 12.0, 2)
        ai_provider = MockSummaryProvider(
            json.dumps(
                {
                    "highlights": [
                        f"{TEAM_A.name} posted 4/1 in 0.2 overs.",
                        "A. Rao scored 4 runs off 2 balls.",
                        "M. Patel claimed 1 wicket for 4 runs.",
                    ]
                }
            )
        )
        app.state.innings_summary_service = InningsSummaryService(ai_provider)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post(f"/api/matches/{slug}/summaries")
            assert resp.status_code == 200
            items = resp.json()
            assert len(items) == 1
            assert items[0]["source"] == "ai"
            assert len(items[0]["highlights"]) == 3
            assert ai_provider.calls == 1

            # Idempotent: calling again returns existing summary without re-calling AI
            resp2 = await client.get(f"/api/matches/{slug}/summaries")
            assert resp2.status_code == 200
            assert len(resp2.json()) == 1
            assert ai_provider.calls == 1

            resp3 = await client.post(f"/api/matches/{slug}/summaries")
            assert resp3.status_code == 200
            assert ai_provider.calls == 1

        # 2. Numeric hallucination rejected -> deterministic fallback stored
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    delete(InningsSummary).where(InningsSummary.innings_id == innings_id)
                )
        hallucinating = MockSummaryProvider(
            json.dumps(
                {
                    "highlights": [
                        "Team finished on 250/3 in 20 overs.",
                        "A. Rao smashed a brilliant 112 not out.",
                        "M. Patel took 5 wickets.",
                    ]
                }
            )
        )
        async with AsyncSessionLocal() as session:
            async with session.begin():
                innings_obj = await session.get(Innings, innings_id)
                assert innings_obj is not None
                summary = await InningsSummaryService(hallucinating).generate_and_store(
                    session, innings=innings_obj
                )
                assert summary is not None
                assert summary.source == "fallback"
                assert len(summary.highlights) == 3
                assert "250" not in " ".join(summary.highlights)
                assert "112" not in " ".join(summary.highlights)

        # 3. AI provider failure -> deterministic fallback stored
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    delete(InningsSummary).where(InningsSummary.innings_id == innings_id)
                )
        failing = MockSummaryProvider(AIProviderError("Gemini unavailable"))
        async with AsyncSessionLocal() as session:
            async with session.begin():
                innings_obj = await session.get(Innings, innings_id)
                assert innings_obj is not None
                summary = await InningsSummaryService(failing).generate_and_store(
                    session, innings=innings_obj
                )
                assert summary is not None
                assert summary.source == "fallback"
                assert len(summary.highlights) == 3
                assert summary.last_error is not None
    finally:
        await _cleanup_match(match_id)
        await engine.dispose()
