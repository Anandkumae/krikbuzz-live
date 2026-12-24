import uuid
from uuid import UUID

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ball import Ball
from app.models.innings import Innings
from app.models.leaderboard_outbox import LeaderboardOutbox
from app.models.match import Match
from app.models.over_result import OverResult
from app.models.prediction import Prediction
from app.models.user import User
from app.schemas.leaderboard import LeaderboardEntry
from app.schemas.realtime import RealtimeLeaderboardEvent
from app.services.matches import get_match_by_identifier

PREDICTION_BUCKETS = ("0-5", "6-10", "11+")


class PredictionMatchNotFoundError(Exception):
    pass


class PredictionInningsNotFoundError(Exception):
    pass


class PredictionWindowClosedError(Exception):
    pass


class DuplicatePredictionError(Exception):
    pass


class InvalidPredictionOverError(Exception):
    pass


def bucket_for_runs(runs: int) -> str:
    if runs <= 5:
        return "0-5"
    if runs <= 10:
        return "6-10"
    return "11+"


async def create_prediction(
    session: AsyncSession,
    *,
    match_identifier: str,
    user: User,
    innings_number: int,
    over_number: int,
    bucket: str,
) -> Prediction:
    if not 1 <= over_number <= settings.simulator_max_overs:
        raise InvalidPredictionOverError

    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise PredictionMatchNotFoundError
    match = await session.scalar(
        select(Match).where(Match.id == match.id).with_for_update()
    )
    if match is None:
        raise PredictionMatchNotFoundError

    innings = await session.scalar(
        select(Innings).where(
            Innings.match_id == match.id,
            Innings.cycle_number == match.current_cycle,
            Innings.innings_number == innings_number,
        )
    )
    if innings is None:
        raise PredictionInningsNotFoundError
    if innings.status == "completed":
        raise PredictionWindowClosedError

    delivery_started = await session.scalar(
        select(Ball.id)
        .where(
            Ball.innings_id == innings.id,
            Ball.over_number == over_number,
        )
        .limit(1)
    )
    if delivery_started is not None:
        raise PredictionWindowClosedError

    existing = await session.scalar(
        select(Prediction.id).where(
            Prediction.user_id == user.id,
            Prediction.match_id == match.id,
            Prediction.innings_id == innings.id,
            Prediction.over_number == over_number,
        )
    )
    if existing is not None:
        raise DuplicatePredictionError

    prediction = Prediction(
        user_id=user.id,
        match_id=match.id,
        innings_id=innings.id,
        over_number=over_number,
        bucket=bucket,
    )
    session.add(prediction)
    await session.flush()
    return prediction


async def get_leaderboard(
    session: AsyncSession,
    *,
    match_id: UUID,
) -> list[LeaderboardEntry]:
    correct_count = func.sum(
        case((Prediction.points == 10, 1), else_=0)
    )
    total_points = func.sum(Prediction.points)
    prediction_count = func.count(Prediction.id)
    rows = await session.execute(
        select(
            User.id,
            User.name,
            total_points,
            correct_count,
            prediction_count,
        )
        .join(Prediction, Prediction.user_id == User.id)
        .where(Prediction.match_id == match_id)
        .group_by(User.id, User.name)
        .order_by(total_points.desc(), correct_count.desc(), User.id.asc())
    )
    return [
        LeaderboardEntry(
            rank=rank,
            user_id=row[0],
            display_name=row[1],
            total_points=int(row[2] or 0),
            correct_predictions=int(row[3] or 0),
            total_predictions=int(row[4] or 0),
        )
        for rank, row in enumerate(rows, start=1)
    ]


async def settle_over(
    session: AsyncSession,
    *,
    innings: Innings,
    over_number: int,
) -> bool:
    match = await session.scalar(
        select(Match)
        .where(Match.id == innings.match_id)
        .with_for_update()
    )
    if match is None:
        raise PredictionMatchNotFoundError

    ball_count = await session.scalar(
        select(func.count(Ball.id)).where(
            Ball.innings_id == innings.id,
            Ball.over_number == over_number,
        )
    )
    if not ball_count:
        return False

    legal_ball_count = await session.scalar(
        select(func.count(Ball.id)).where(
            Ball.innings_id == innings.id,
            Ball.over_number == over_number,
            Ball.is_legal.is_(True),
        )
    )
    if (legal_ball_count or 0) < 6 and innings.status != "completed":
        return False

    total_runs = await session.scalar(
        select(func.coalesce(func.sum(Ball.total_runs), 0)).where(
            Ball.innings_id == innings.id,
            Ball.over_number == over_number,
        )
    )
    total_runs = int(total_runs or 0)
    actual_bucket = bucket_for_runs(total_runs)
    last_seq = await session.scalar(
        select(func.max(Ball.seq)).where(
            Ball.innings_id == innings.id,
            Ball.over_number == over_number,
        )
    )
    if last_seq is None:
        raise RuntimeError("Settled over has no persisted deliveries")
    result_id = await session.scalar(
        insert(OverResult)
        .values(
            match_id=match.id,
            seq=last_seq,
            innings_id=innings.id,
            over_number=over_number,
            total_runs=total_runs,
            actual_bucket=actual_bucket,
        )
        .on_conflict_do_nothing(
            index_elements=[OverResult.innings_id, OverResult.over_number]
        )
        .returning(OverResult.id)
    )
    if result_id is None:
        return False

    bucket_index = PREDICTION_BUCKETS.index(actual_bucket)
    adjacent_buckets = [
        PREDICTION_BUCKETS[index]
        for index in (bucket_index - 1, bucket_index + 1)
        if 0 <= index < len(PREDICTION_BUCKETS)
    ]
    score = case(
        (Prediction.bucket == actual_bucket, 10),
        (Prediction.bucket.in_(adjacent_buckets), 3),
        else_=0,
    )
    changed_predictions = await session.scalars(
        update(Prediction)
        .where(
            Prediction.innings_id == innings.id,
            Prediction.over_number == over_number,
            Prediction.points != score,
        )
        .values(points=score)
        .returning(Prediction.id)
    )
    if changed_predictions.all():
        event = RealtimeLeaderboardEvent(
            event_id=uuid.uuid4(),
            match_id=match.slug or str(match.id),
            seq=last_seq,
            leaderboard=await get_leaderboard(session, match_id=match.id),
        )
        session.add(
            LeaderboardOutbox(
                match_id=match.id,
                over_result_id=result_id,
                payload=event.model_dump(mode="json", by_alias=True),
            )
        )
    return True
