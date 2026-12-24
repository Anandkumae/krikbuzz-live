import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import uuid4

from app.models import Ball, ChatMessage, Innings, Match, Prediction, User


async def create_match_tree(session: AsyncSession) -> tuple[User, Match, Innings]:
    user = User(email="fan@example.test", password_hash="hash", name="Fan")
    match = Match(name="Test Match", team_a="A", team_b="B")
    session.add_all([user, match])
    await session.flush()

    innings = Innings(
        match_id=match.id,
        innings_number=1,
        cycle_number=1,
        batting_team="A",
        bowling_team="B",
    )
    session.add(innings)
    await session.flush()
    return user, match, innings


@pytest.mark.asyncio
async def test_database_connection(db_session: AsyncSession) -> None:
    result = await db_session.execute(text("SELECT 1"))
    assert result.scalar_one() == 1


@pytest.mark.asyncio
async def test_model_relationships(db_session: AsyncSession) -> None:
    user, match, innings = await create_match_tree(db_session)
    ball = Ball(
        match=match,
        innings=innings,
        seq=1,
        over_number=1,
        ball_number=1,
        batter="Batter",
        bowler="Bowler",
        batter_runs=4,
        extras=0,
        total_runs=4,
    )
    prediction = Prediction(
        user=user,
        match=match,
        innings=innings,
        over_number=1,
        bucket="0-5",
    )
    message = ChatMessage(
        user=user,
        match=match,
        text="Good shot",
    )
    db_session.add_all([ball, prediction, message])
    await db_session.flush()

    assert ball.innings is innings
    assert ball.match is match
    assert prediction.user is user
    assert message.match is match


@pytest.mark.asyncio
async def test_ball_sequence_is_unique_per_match(db_session: AsyncSession) -> None:
    _, match, innings = await create_match_tree(db_session)
    first = Ball(
        match=match,
        innings=innings,
        seq=1,
        over_number=1,
        ball_number=1,
        batter="Batter",
        bowler="Bowler",
        batter_runs=0,
        extras=0,
        total_runs=0,
    )
    second = Ball(
        match=match,
        innings=innings,
        seq=1,
        over_number=1,
        ball_number=2,
        batter="Batter",
        bowler="Bowler",
        batter_runs=0,
        extras=0,
        total_runs=0,
    )
    db_session.add_all([first, second])

    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_prediction_is_unique_per_user_match_innings_over(
    db_session: AsyncSession,
) -> None:
    user, match, innings = await create_match_tree(db_session)
    db_session.add(
        Prediction(
            user=user,
            match=match,
            innings=innings,
            over_number=1,
            bucket="0-5",
        )
    )
    await db_session.flush()
    db_session.add(
        Prediction(
            user=user,
            match=match,
            innings=innings,
            over_number=1,
            bucket="6-10",
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_invalid_role_is_rejected_by_database(db_session: AsyncSession) -> None:
    db_session.add(
        User(
            email="invalid-role@example.test",
            password_hash="hash",
            name="Invalid",
            role="superuser",
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_negative_runs_are_rejected_by_database(db_session: AsyncSession) -> None:
    _, match, innings = await create_match_tree(db_session)
    db_session.add(
        Ball(
            match=match,
            innings=innings,
            seq=1,
            over_number=1,
            ball_number=1,
            batter="Batter",
            bowler="Bowler",
            batter_runs=-1,
            extras=0,
            total_runs=-1,
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_ball_requires_existing_match_and_innings(
    db_session: AsyncSession,
) -> None:
    db_session.add(
        Ball(
            match_id=uuid4(),
            innings_id=uuid4(),
            seq=1,
            over_number=1,
            ball_number=1,
            batter="Batter",
            bowler="Bowler",
            batter_runs=0,
            extras=0,
            total_runs=0,
        )
    )

    with pytest.raises(IntegrityError):
        await db_session.flush()
