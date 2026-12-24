from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ball import Ball
from app.models.innings import Innings
from app.schemas.realtime import RealtimeBallEvent


async def match_high_water_mark(session: AsyncSession, match_id: UUID) -> int:
    result = await session.scalar(
        select(func.coalesce(func.max(Ball.seq), 0)).where(Ball.match_id == match_id)
    )
    return int(result or 0)


async def replay_match_events(
    session: AsyncSession,
    *,
    match_id: UUID,
    match_identifier: str,
    after_seq: int,
    through_seq: int,
) -> list[RealtimeBallEvent]:
    if through_seq <= after_seq:
        return []
    rows = await session.execute(
        select(Ball, Innings)
        .join(Innings, Ball.innings_id == Innings.id)
        .where(
            Ball.match_id == match_id,
            Ball.seq > after_seq,
            Ball.seq <= through_seq,
        )
        .order_by(Ball.seq)
    )
    return [
        RealtimeBallEvent(
            seq=ball.seq,
            match_id=match_identifier,
            innings=innings.innings_number,
            over=ball.over_number,
            ball=ball.ball_number,
            runs=ball.total_runs,
            wicket=ball.is_wicket,
            timestamp=ball.created_at,
        )
        for ball, innings in rows
    ]
