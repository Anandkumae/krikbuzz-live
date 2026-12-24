from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.ball import Ball
from app.models.ball_outbox import BallOutbox
from app.models.innings import Innings
from app.models.match import Match
from app.schemas.ball import BallRead
from app.schemas.scoring import (
    BatterStatistics,
    BowlerStatistics,
    InningsScorecard,
)
from app.schemas.realtime import RealtimeBallEvent
from app.services.ai.commentary_service import enqueue_commentary_job
from app.simulator.delivery_engine import DeliveryOutcome, format_commentary

BOWLER_CREDITED_DISMISSALS = (
    "bowled",
    "caught",
    "lbw",
    "stumped",
    "hit_wicket",
)


async def persist_delivery(
    session: AsyncSession,
    *,
    match_id: UUID,
    innings: Innings,
    batter: str,
    bowler: str,
    outcome: DeliveryOutcome,
    legal_balls_before: int,
) -> Ball:
    match = await session.scalar(
        select(Match).where(Match.id == match_id).with_for_update()
    )
    if match is None or innings.match_id != match_id:
        raise ValueError("The innings does not belong to an existing match")

    highest_stored_seq = await session.scalar(
        select(func.max(Ball.seq)).where(Ball.match_id == match_id)
    )
    match.last_ball_seq = max(match.last_ball_seq, highest_stored_seq or 0) + 1
    ball = Ball(
        match_id=match_id,
        innings_id=innings.id,
        seq=match.last_ball_seq,
        over_number=legal_balls_before // 6 + 1,
        ball_number=legal_balls_before % 6 + 1,
        batter=batter,
        bowler=bowler,
        batter_runs=outcome.batter_runs,
        extras=outcome.extras,
        total_runs=outcome.total_runs,
        extra_type=outcome.extra_type,
        is_legal=outcome.is_legal,
        is_wicket=outcome.is_wicket,
        dismissal_type=outcome.dismissal_type,
        commentary=format_commentary(batter, outcome),
    )
    session.add(ball)
    await session.flush()
    realtime_event = RealtimeBallEvent(
        seq=ball.seq,
        match_id=match.slug or str(match.id),
        innings=innings.innings_number,
        over=ball.over_number,
        ball=ball.ball_number,
        runs=ball.total_runs,
        wicket=ball.is_wicket,
        timestamp=ball.created_at,
    )
    session.add(
        BallOutbox(
            match_id=match_id,
            seq=ball.seq,
            payload=realtime_event.model_dump(mode="json", by_alias=True),
        )
    )
    await enqueue_commentary_job(
        session,
        ball=ball,
        match_identifier=match.slug or str(match.id),
        innings_number=innings.innings_number,
    )
    await session.flush()
    return ball


async def score_innings(
    session: AsyncSession,
    innings: Innings,
) -> InningsScorecard:
    aggregate = await session.execute(
        select(
            func.coalesce(func.sum(Ball.total_runs), 0),
            func.coalesce(func.sum(case((Ball.is_wicket.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((Ball.is_legal.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(Ball.extras), 0),
        ).where(Ball.innings_id == innings.id)
    )
    runs, wickets, legal_balls, extras = aggregate.one()
    runs = int(runs)
    wickets = int(wickets)
    legal_balls = int(legal_balls)
    extras = int(extras)
    overs = f"{legal_balls // 6}.{legal_balls % 6}"
    run_rate = round(runs / (legal_balls / 6), 2) if legal_balls else 0.0
    current_over_number = max(1, (legal_balls - 1) // 6 + 1) if innings.status == "completed" else legal_balls // 6 + 1

    current_over_runs = await session.scalar(
        select(func.coalesce(func.sum(Ball.total_runs), 0)).where(
            Ball.innings_id == innings.id,
            Ball.over_number == current_over_number,
        )
    )

    batter_faced = case(
        (
            or_(Ball.extra_type.is_(None), Ball.extra_type != "wide"),
            1,
        ),
        else_=0,
    )
    batter_rows = await session.execute(
        select(
            Ball.batter,
            func.coalesce(func.sum(Ball.batter_runs), 0),
            func.coalesce(func.sum(batter_faced), 0),
            func.coalesce(func.sum(case((Ball.batter_runs == 4, 1), else_=0)), 0),
            func.coalesce(func.sum(case((Ball.batter_runs == 6, 1), else_=0)), 0),
        )
        .where(Ball.innings_id == innings.id)
        .group_by(Ball.batter)
        .order_by(func.sum(Ball.batter_runs).desc(), Ball.batter)
    )
    batters = [
        BatterStatistics(
            batter=row[0],
            runs=int(row[1]),
            balls_faced=int(row[2]),
            fours=int(row[3]),
            sixes=int(row[4]),
        )
        for row in batter_rows
    ]

    bowler_extras = case(
        (Ball.extra_type.in_(("bye", "leg_bye")), 0),
        else_=Ball.extras,
    )
    bowler_wicket = case(
        (
            and_(
                Ball.is_wicket.is_(True),
                Ball.dismissal_type.in_(BOWLER_CREDITED_DISMISSALS),
            ),
            1,
        ),
        else_=0,
    )
    bowler_rows = await session.execute(
        select(
            Ball.bowler,
            func.coalesce(func.sum(Ball.batter_runs + bowler_extras), 0),
            func.coalesce(func.sum(case((Ball.is_legal.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(bowler_wicket), 0),
        )
        .where(Ball.innings_id == innings.id)
        .group_by(Ball.bowler)
        .order_by(func.sum(bowler_wicket).desc(), Ball.bowler)
    )
    bowlers = [
        BowlerStatistics(
            bowler=row[0],
            runs_conceded=int(row[1]),
            legal_balls=int(row[2]),
            wickets=int(row[3]),
        )
        for row in bowler_rows
    ]

    extras_rows = await session.execute(
        select(Ball.extra_type, func.sum(Ball.extras))
        .where(Ball.innings_id == innings.id, Ball.extra_type.is_not(None))
        .group_by(Ball.extra_type)
    )
    extras_by_type = {str(kind): int(total) for kind, total in extras_rows}

    return InningsScorecard(
        innings_number=innings.innings_number,
        cycle_number=innings.cycle_number,
        batting_team=innings.batting_team,
        bowling_team=innings.bowling_team,
        runs=runs,
        wickets=wickets,
        legal_balls=legal_balls,
        overs=overs,
        run_rate=run_rate,
        extras=extras,
        extras_by_type=extras_by_type,
        current_over_number=current_over_number,
        current_over_runs=int(current_over_runs or 0),
        batters=batters,
        bowlers=bowlers,
    )


def ball_event(ball: Ball, innings: Innings) -> BallRead:
    return BallRead(
        type="ball",
        id=ball.id,
        match_id=ball.match_id,
        innings_id=ball.innings_id,
        innings_number=innings.innings_number,
        cycle_number=innings.cycle_number,
        seq=ball.seq,
        over_number=ball.over_number,
        ball_number=ball.ball_number,
        batter=ball.batter,
        bowler=ball.bowler,
        batter_runs=ball.batter_runs,
        extras=ball.extras,
        total_runs=ball.total_runs,
        extra_type=ball.extra_type,
        is_legal=ball.is_legal,
        is_wicket=ball.is_wicket,
        dismissal_type=ball.dismissal_type,
        commentary=ball.commentary,
        created_at=ball.created_at,
    )
