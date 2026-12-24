import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.database import AsyncSessionLocal, engine
from app.core.security import create_access_token
from app.main import app
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.match import Match
from app.models.user import User
from app.services.ai.base_provider import AIProvider, AIProviderError, AIResponse
from app.services.ai.match_qa_service import (
    INSUFFICIENT_DATA_MESSAGE,
    MatchQAService,
    QuestionCategory,
    classify_question,
    validate_answer_numbers,
)
from app.services.scoring import persist_delivery
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.teams import TEAM_A, TEAM_B


class MockQAProvider(AIProvider):
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls: list[dict[str, object]] = []

    @property
    def provider_name(self) -> str:
        return "mock-qa"

    async def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_output_tokens: int = 200,
        timeout_seconds: float | None = None,
        json_mode: bool = False,
    ) -> AIResponse:
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        if isinstance(self.reply, Exception):
            raise self.reply
        return AIResponse(text=self.reply, model="mock-gemini", provider="mock-qa")


async def _seed_match_with_balls(*, empty: bool = False) -> tuple[Match, User]:
    slug = f"qa-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            user = User(
                email=f"{uuid4()}@example.com",
                password_hash="unused-test-hash",
                name="QA Fan",
                role="fan",
            )
            match = Match(
                slug=slug,
                name="QA Test Match",
                team_a=TEAM_A.name,
                team_b=TEAM_B.name,
                status="live",
                current_innings=1,
                current_cycle=1,
            )
            session.add_all((user, match))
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

            if not empty:
                # Over 1 bowled by Bowler One (6 legal balls, 14 runs, 1 wicket)
                over_1 = [
                    ("Virat Sharma", "Bowler One", DeliveryOutcome(4, 0, None, True, False, None, False)),
                    ("Virat Sharma", "Bowler One", DeliveryOutcome(6, 0, None, True, False, None, False)),
                    ("Virat Sharma", "Bowler One", DeliveryOutcome(0, 0, None, True, True, "bowled", False)),
                    ("Rohit Nair", "Bowler One", DeliveryOutcome(1, 0, None, True, False, None, True)),
                    ("Virat Sharma", "Bowler One", DeliveryOutcome(2, 0, None, True, False, None, False)),
                    ("Virat Sharma", "Bowler One", DeliveryOutcome(1, 0, None, True, False, None, True)),
                ]
                legal_before = 0
                for batter, bowler, outcome in over_1:
                    await persist_delivery(
                        session,
                        match_id=match.id,
                        innings=innings,
                        batter=batter,
                        bowler=bowler,
                        outcome=outcome,
                        legal_balls_before=legal_before,
                    )
                    if outcome.is_legal:
                        legal_before += 1

                # Over 2 bowled by Bowler Two (1 ball so far: 4 runs)
                await persist_delivery(
                    session,
                    match_id=match.id,
                    innings=innings,
                    batter="Rohit Nair",
                    bowler="Bowler Two",
                    outcome=DeliveryOutcome(4, 0, None, True, False, None, False),
                    legal_balls_before=legal_before,
                )

            return match, user


async def _cleanup(match: Match, user: User) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                delete(BallOutbox).where(BallOutbox.match_id == match.id)
            )
            await session.execute(delete(Ball).where(Ball.match_id == match.id))
            await session.execute(delete(Innings).where(Innings.match_id == match.id))
            await session.execute(delete(Match).where(Match.id == match.id))
            await session.execute(delete(User).where(User.id == user.id))
    await engine.dispose()


def test_question_classifier_categories() -> None:
    assert classify_question("Who is the top scorer?").category == QuestionCategory.TOP_SCORER
    assert classify_question("Who has taken the most wickets?").category == QuestionCategory.MOST_WICKETS
    batter_q = classify_question("How many runs has Virat Sharma scored?")
    assert batter_q.category == QuestionCategory.BATTER_RUNS
    assert batter_q.batter_query == "Virat Sharma"
    assert classify_question("What is the current score?").category == QuestionCategory.CURRENT_SCORE
    assert classify_question("What is the current run rate?").category == QuestionCategory.CURRENT_RUN_RATE
    assert classify_question("How many wickets have fallen?").category == QuestionCategory.WICKETS_FALLEN
    assert classify_question("What happened in the previous over?").category == QuestionCategory.PREVIOUS_OVER
    assert classify_question("What is the latest ball?").category == QuestionCategory.LATEST_BALL
    assert classify_question("Which bowler is currently bowling?").category == QuestionCategory.CURRENT_BOWLER
    assert classify_question("Who will win the World Cup next year?").category == QuestionCategory.UNSUPPORTED


def test_numeric_hallucination_validator() -> None:
    facts = {"runs": 18, "wickets": 1, "overs": "1.1", "run_rate": 15.43}
    assert validate_answer_numbers("Score is 18/1 in 1.1 overs at 15.43.", facts) is True
    assert validate_answer_numbers("Score is 18/1 with 50 runs predicted.", facts) is False
    assert validate_answer_numbers("He scored 99 runs.", facts) is False


@pytest.mark.asyncio
async def test_ask_top_scorer_and_most_wickets_and_current_score() -> None:
    match, user = await _seed_match_with_balls()
    try:
        token = create_access_token(user)
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            # Top scorer: Virat Sharma (13 runs off 5 balls)
            provider = MockQAProvider(
                "Virat Sharma is the top scorer with 13 runs."
            )
            app.state.match_qa_service = MatchQAService(provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "Who is the top scorer?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json() == {
                "answer": "Virat Sharma is the top scorer with 13 runs."
            }
            assert len(provider.calls) == 1
            facts_json = json.loads(
                provider.calls[0]["user_prompt"].split("Verified match data (use ONLY these facts):\n", 1)[1]
            )
            assert facts_json["top_scorers"][0]["batter"] == "Virat Sharma"
            assert facts_json["top_scorers"][0]["runs"] == 13

            # Highest wicket taker: Bowler One (1 wicket)
            wicket_provider = MockQAProvider(
                "Bowler One has taken the most wickets with 1 wicket."
            )
            app.state.match_qa_service = MatchQAService(wicket_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "Who has taken the most wickets?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert "Bowler One" in resp.json()["answer"]
            assert "1 wicket" in resp.json()["answer"]

            # Current score: 18/1 in 1.1 overs
            score_provider = MockQAProvider(
                "The current score is 18/1 in 1.1 overs."
            )
            app.state.match_qa_service = MatchQAService(score_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "What is the current score?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json() == {
                "answer": "The current score is 18/1 in 1.1 overs."
            }

            # Previous over & latest ball & current bowler
            prev_provider = MockQAProvider(
                "In over 1, 14 runs were scored and 1 wicket fell."
            )
            app.state.match_qa_service = MatchQAService(prev_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "What happened in the previous over?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert "14" in resp.json()["answer"]

            bowler_provider = MockQAProvider(
                "Bowler Two is currently bowling."
            )
            app.state.match_qa_service = MatchQAService(bowler_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "Which bowler is currently bowling?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert "Bowler Two" in resp.json()["answer"]

            # Unsupported question: refuses without calling LLM
            unsupported_provider = MockQAProvider("Should never be called.")
            app.state.match_qa_service = MatchQAService(unsupported_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "What is the weather forecast tomorrow?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json() == {"answer": INSUFFICIENT_DATA_MESSAGE}
            assert len(unsupported_provider.calls) == 0

            # Numeric hallucination attempt: rejected and refused
            hallucinating_provider = MockQAProvider(
                "Virat Sharma has scored 99 runs off 12 balls."
            )
            app.state.match_qa_service = MatchQAService(hallucinating_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "Who is the top scorer?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json() == {"answer": INSUFFICIENT_DATA_MESSAGE}
            assert "99" not in resp.json()["answer"]

            # Provider failure: safe refusal
            failing_provider = MockQAProvider(AIProviderError("Gemini down"))
            app.state.match_qa_service = MatchQAService(failing_provider)
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "What is the current score?"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json() == {"answer": INSUFFICIENT_DATA_MESSAGE}

            # Incorrect match ID -> 404
            resp = await client.post(
                f"/api/matches/nonexistent-{uuid4()}/ask",
                json={"question": "What is the current score?"},
                headers=headers,
            )
            assert resp.status_code == 404
    finally:
        await _cleanup(match, user)


@pytest.mark.asyncio
async def test_ask_empty_match_data_returns_refusal() -> None:
    match, user = await _seed_match_with_balls(empty=True)
    try:
        token = create_access_token(user)
        provider = MockQAProvider("Should not be called on empty data.")
        app.state.match_qa_service = MatchQAService(provider)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.post(
                f"/api/matches/{match.slug}/ask",
                json={"question": "Who is the top scorer?"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 200
            assert resp.json() == {"answer": INSUFFICIENT_DATA_MESSAGE}
            assert len(provider.calls) == 0
    finally:
        await _cleanup(match, user)
