import asyncio
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal, engine
from app.core.security import create_access_token
from app.dependencies.database import get_db
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.models.match import Match
from app.models.over_result import OverResult
from app.models.prediction import Prediction
from app.models.user import User
from app.routers.matches import router as matches_router
from app.services.predictions import (
    DuplicatePredictionError,
    PredictionWindowClosedError,
    bucket_for_runs,
    create_prediction,
    get_leaderboard,
    settle_over,
)
from app.services.scoring import persist_delivery
from app.simulator.delivery_engine import DeliveryOutcome
from app.simulator.engine import Simulator
from app.simulator.teams import TEAM_A, TEAM_B

prediction_test_app = FastAPI()
prediction_test_app.include_router(matches_router)


@pytest.fixture
async def prediction_client(
    db_session: AsyncSession,
) -> AsyncIterator[AsyncClient]:
    async def override_get_db():
        yield db_session

    prediction_test_app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=prediction_test_app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        prediction_test_app.dependency_overrides.pop(get_db, None)


async def create_match_with_innings(
    session: AsyncSession,
    *,
    slug: str | None = None,
    innings_count: int = 1,
) -> tuple[Match, list[Innings]]:
    match = Match(
        slug=slug or f"predictions-{uuid4()}",
        name="Prediction test",
        team_a=TEAM_A.name,
        team_b=TEAM_B.name,
        status="live",
        current_innings=1,
        current_cycle=1,
    )
    session.add(match)
    await session.flush()
    innings = [
        Innings(
            match_id=match.id,
            innings_number=number,
            cycle_number=1,
            batting_team=TEAM_A.name if number == 1 else TEAM_B.name,
            bowling_team=TEAM_B.name if number == 1 else TEAM_A.name,
            status="in_progress",
        )
        for number in range(1, innings_count + 1)
    ]
    session.add_all(innings)
    await session.flush()
    return match, innings


async def create_user(
    session: AsyncSession,
    *,
    name: str,
    role: str = "fan",
) -> User:
    user = User(
        email=f"{uuid4()}@example.com",
        password_hash="unused-test-hash",
        name=name,
        role=role,
    )
    session.add(user)
    await session.flush()
    return user


async def submit(
    client: AsyncClient,
    *,
    user: User,
    match_identifier: str,
    innings: int = 1,
    over: int = 1,
    bucket: str = "6-10",
) -> tuple[int, dict]:
    response = await client.post(
        f"/api/matches/{match_identifier}/predictions",
        headers={"Authorization": f"Bearer {create_access_token(user)}"},
        json={"innings": innings, "over": over, "bucket": bucket},
    )
    return response.status_code, response.json()


@pytest.mark.asyncio
async def test_prediction_validation_and_fan_only_access(
    prediction_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    match, innings = await create_match_with_innings(db_session, innings_count=2)
    fan = await create_user(db_session, name="Fan")
    admin = await create_user(db_session, name="Admin", role="admin")

    valid_status, payload = await submit(
        prediction_client,
        user=fan,
        match_identifier=match.slug or "",
    )
    duplicate_status, _ = await submit(
        prediction_client,
        user=fan,
        match_identifier=match.slug or "",
    )
    other_innings_status, _ = await submit(
        prediction_client,
        user=fan,
        match_identifier=match.slug or "",
        innings=2,
    )
    admin_status, _ = await submit(
        prediction_client,
        user=admin,
        match_identifier=match.slug or "",
        over=2,
    )
    unauthenticated = await prediction_client.post(
        f"/api/matches/{match.slug}/predictions",
        json={"innings": 1, "over": 2, "bucket": "6-10"},
    )
    invalid_bucket = await prediction_client.post(
        f"/api/matches/{match.slug}/predictions",
        headers={"Authorization": f"Bearer {create_access_token(fan)}"},
        json={"innings": 1, "over": 2, "bucket": "5-10"},
    )
    invalid_over = await prediction_client.post(
        f"/api/matches/{match.slug}/predictions",
        headers={"Authorization": f"Bearer {create_access_token(fan)}"},
        json={"innings": 1, "over": 21, "bucket": "6-10"},
    )
    missing_innings = await prediction_client.post(
        f"/api/matches/{match.slug}/predictions",
        headers={"Authorization": f"Bearer {create_access_token(fan)}"},
        json={"innings": 3, "over": 2, "bucket": "6-10"},
    )
    missing_match = await prediction_client.post(
        "/api/matches/no-such-match/predictions",
        headers={"Authorization": f"Bearer {create_access_token(fan)}"},
        json={"innings": 1, "over": 2, "bucket": "6-10"},
    )

    assert valid_status == 201
    assert payload["innings"] == 1
    assert payload["over"] == 1
    assert payload["bucket"] == "6-10"
    assert payload["points"] == 0
    assert duplicate_status == 409
    assert other_innings_status == 201
    assert admin_status == 403
    assert unauthenticated.status_code == 401
    assert invalid_bucket.status_code == 422
    assert invalid_over.status_code == 422
    assert missing_innings.status_code == 404
    assert missing_match.status_code == 404
    assert innings[0].id != innings[1].id


@pytest.mark.parametrize(
    ("runs", "expected_bucket"),
    ((0, "0-5"), (5, "0-5"), (6, "6-10"), (10, "6-10"), (11, "11+")),
)
def test_run_totals_map_to_prediction_buckets(
    runs: int,
    expected_bucket: str,
) -> None:
    assert bucket_for_runs(runs) == expected_bucket


@pytest.mark.asyncio
async def test_prediction_window_closes_on_first_delivery(
    prediction_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    match, (innings,) = await create_match_with_innings(db_session)
    fan = await create_user(db_session, name="Fan")
    await persist_delivery(
        db_session,
        match_id=match.id,
        innings=innings,
        batter=TEAM_A.batters[0],
        bowler=TEAM_B.bowlers[0],
        outcome=DeliveryOutcome(0, 1, "wide", False, False, None, False),
        legal_balls_before=0,
    )

    status_code, payload = await submit(
        prediction_client,
        user=fan,
        match_identifier=match.slug or "",
    )

    assert status_code == 409
    assert "over has started" in payload["detail"]


@pytest.mark.asyncio
async def test_over_scoring_is_idempotent_and_ranks_exact_adjacent_and_wrong(
    prediction_client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    match, (innings,) = await create_match_with_innings(db_session)
    exact = await create_user(db_session, name="Exact")
    adjacent = await create_user(db_session, name="Adjacent")
    adjacent_tie = await create_user(db_session, name="Adjacent tie")
    incorrect = await create_user(db_session, name="Incorrect")
    predictions = [
        Prediction(
            user_id=exact.id,
            match_id=match.id,
            innings_id=innings.id,
            over_number=1,
            bucket="0-5",
        ),
        Prediction(
            user_id=adjacent.id,
            match_id=match.id,
            innings_id=innings.id,
            over_number=1,
            bucket="6-10",
        ),
        Prediction(
            user_id=incorrect.id,
            match_id=match.id,
            innings_id=innings.id,
            over_number=1,
            bucket="11+",
        ),
        Prediction(
            user_id=adjacent_tie.id,
            match_id=match.id,
            innings_id=innings.id,
            over_number=1,
            bucket="6-10",
        ),
    ]
    db_session.add_all(predictions)
    await db_session.flush()

    outcomes = [
        DeliveryOutcome(1, 0, None, True, False, None, True),
        DeliveryOutcome(1, 0, None, True, False, None, True),
        DeliveryOutcome(1, 0, None, True, False, None, True),
        DeliveryOutcome(1, 0, None, True, False, None, True),
        DeliveryOutcome(0, 0, None, True, False, None, False),
        DeliveryOutcome(0, 1, "bye", True, False, None, True),
    ]
    for ball_index, outcome in enumerate(outcomes):
        await persist_delivery(
            db_session,
            match_id=match.id,
            innings=innings,
            batter=TEAM_A.batters[0],
            bowler=TEAM_B.bowlers[0],
            outcome=outcome,
            legal_balls_before=ball_index,
        )

    first_settlement = await settle_over(
        db_session,
        innings=innings,
        over_number=1,
    )
    second_settlement = await settle_over(
        db_session,
        innings=innings,
        over_number=1,
    )
    for prediction in predictions:
        await db_session.refresh(prediction)
    leaderboard = await get_leaderboard(db_session, match_id=match.id)
    leaderboard_response = await prediction_client.get(
        f"/api/matches/{match.slug}/leaderboard"
    )
    result_count = await db_session.scalar(
        select(func.count()).select_from(OverResult).where(
            OverResult.innings_id == innings.id,
            OverResult.over_number == 1,
        )
    )
    event_count = await db_session.scalar(
        select(func.count()).select_from(LeaderboardOutbox).where(
            LeaderboardOutbox.match_id == match.id,
        )
    )

    assert first_settlement is True
    assert second_settlement is False
    assert [prediction.points for prediction in predictions] == [10, 3, 0, 3]
    assert [entry.display_name for entry in leaderboard] == [
        "Exact",
        *[
            user.name
            for user in sorted(
                (adjacent, adjacent_tie),
                key=lambda user: str(user.id),
            )
        ],
        "Incorrect",
    ]
    assert [entry.total_points for entry in leaderboard] == [10, 3, 3, 0]
    assert [entry.correct_predictions for entry in leaderboard] == [1, 0, 0, 0]
    assert leaderboard_response.status_code == 200
    assert leaderboard_response.json() == [
        entry.model_dump(mode="json") for entry in leaderboard
    ]
    assert result_count == 1
    assert event_count == 1
    result = await db_session.scalar(
        select(OverResult).where(
            OverResult.innings_id == innings.id,
            OverResult.over_number == 1,
        )
    )
    assert result is not None
    assert result.total_runs == 5
    assert result.actual_bucket == "0-5"
class ZeroRunRandom:
    def choices(self, population, weights=None, *, k=1):
        if weights is not None and len(weights) != len(population):
            raise ValueError("weights and population must have equal lengths")
        selected = "normal" if population[0] == "normal" else 0
        return [selected for _ in range(k)]

    def random(self) -> float:
        return 1.0


@pytest.mark.asyncio
async def test_simulator_settles_prediction_after_over_completion(
    db_session: AsyncSession,
) -> None:
    match, (innings,) = await create_match_with_innings(db_session)
    fan = await create_user(db_session, name="Over winner")
    prediction = Prediction(
        user_id=fan.id,
        match_id=match.id,
        innings_id=innings.id,
        over_number=1,
        bucket="0-5",
    )
    db_session.add(prediction)
    await db_session.flush()
    simulator = Simulator(rng=ZeroRunRandom(), max_overs=1, match_slug=match.slug or "")

    for _ in range(6):
        await simulator.step(db_session)

    await db_session.refresh(prediction)
    result = await db_session.scalar(
        select(OverResult).where(OverResult.innings_id == innings.id)
    )
    assert result is not None
    assert result.total_runs == 0
    assert result.actual_bucket == "0-5"
    assert prediction.points == 10
    assert innings.status == "completed"


@pytest.mark.asyncio
async def test_simultaneous_duplicate_submissions_accept_only_one() -> None:
    slug = f"parallel-prediction-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match, _ = await create_match_with_innings(
                session,
                slug=slug,
            )
            user = await create_user(session, name="Concurrent fan")
            user_id = user.id

    async def attempt() -> bool:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                user = await session.get(User, user_id)
                assert user is not None
                try:
                    await create_prediction(
                        session,
                        match_identifier=slug,
                        user=user,
                        innings_number=1,
                        over_number=1,
                        bucket="6-10",
                    )
                except DuplicatePredictionError:
                    return False
                return True

    try:
        results = await asyncio.gather(attempt(), attempt())
        assert sorted(results) == [False, True]
    finally:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                match = await session.scalar(
                    select(Match).where(Match.slug == slug)
                )
                assert match is not None
                await session.execute(
                    delete(Prediction).where(Prediction.match_id == match.id)
                )
                await session.execute(
                    delete(User).where(User.id == user_id)
                )
                await session.execute(
                    delete(Innings).where(Innings.match_id == match.id)
                )
                await session.execute(delete(Match).where(Match.id == match.id))
        await engine.dispose()


@pytest.mark.asyncio
async def test_first_delivery_lock_wins_race_with_prediction_submission() -> None:
    slug = f"prediction-ball-race-{uuid4()}"
    async with AsyncSessionLocal() as session:
        async with session.begin():
            match, (innings,) = await create_match_with_innings(
                session,
                slug=slug,
            )
            user = await create_user(session, name="Racing fan")
            match_id = match.id
            innings_id = innings.id
            user_id = user.id

    delivery_locked = asyncio.Event()
    release_delivery = asyncio.Event()

    async def persist_first_delivery() -> None:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                match = await session.scalar(
                    select(Match).where(Match.id == match_id).with_for_update()
                )
                innings = await session.get(Innings, innings_id)
                assert match is not None
                assert innings is not None
                await persist_delivery(
                    session,
                    match_id=match_id,
                    innings=innings,
                    batter=TEAM_A.batters[0],
                    bowler=TEAM_B.bowlers[0],
                    outcome=DeliveryOutcome(0, 0, None, True, False, None, False),
                    legal_balls_before=0,
                )
                delivery_locked.set()
                await release_delivery.wait()

    async def submit_prediction() -> bool:
        await delivery_locked.wait()
        async with AsyncSessionLocal() as session:
            async with session.begin():
                user = await session.get(User, user_id)
                assert user is not None
                try:
                    await create_prediction(
                        session,
                        match_identifier=slug,
                        user=user,
                        innings_number=1,
                        over_number=1,
                        bucket="0-5",
                    )
                except PredictionWindowClosedError:
                    return False
                return True

    delivery_task = asyncio.create_task(persist_first_delivery())
    prediction_task = asyncio.create_task(submit_prediction())
    try:
        await asyncio.wait_for(delivery_locked.wait(), timeout=2)
        await asyncio.sleep(0.05)
        release_delivery.set()
        await delivery_task
        prediction_accepted = await prediction_task
        assert prediction_accepted is False
    finally:
        release_delivery.set()
        await asyncio.gather(
            delivery_task,
            prediction_task,
            return_exceptions=True,
        )
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    delete(BallOutbox).where(BallOutbox.match_id == match_id)
                )
                await session.execute(delete(Ball).where(Ball.match_id == match_id))
                await session.execute(
                    delete(Prediction).where(Prediction.match_id == match_id)
                )
                await session.execute(
                    delete(Innings).where(Innings.match_id == match_id)
                )
                await session.execute(delete(User).where(User.id == user_id))
                await session.execute(delete(Match).where(Match.id == match_id))
        await engine.dispose()
