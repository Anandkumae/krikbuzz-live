from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.database import get_db
from app.models.ball import Ball
from app.models.innings import Innings
from app.models.match import Match
from app.schemas.match import MatchRead
from app.schemas.match_feed import BallsResponse
from app.services.matches import get_match_by_identifier
from app.services.scoring import ball_event, score_innings

router = APIRouter(prefix="/api/matches", tags=["matches"])


@router.get("", response_model=list[MatchRead])
async def list_matches(
    session: AsyncSession = Depends(get_db),
) -> list[MatchRead]:
    matches = (
        await session.scalars(select(Match).order_by(Match.created_at, Match.id))
    ).all()
    response: list[MatchRead] = []
    for match in matches:
        innings = await session.scalar(
            select(Innings).where(
                Innings.match_id == match.id,
                Innings.cycle_number == match.current_cycle,
                Innings.innings_number == match.current_innings,
            )
        ) if match.current_innings is not None else None
        score = await score_innings(session, innings) if innings is not None else None
        response.append(
            MatchRead(
                id=match.slug or str(match.id),
                name=match.name,
                team_a=match.team_a,
                team_b=match.team_b,
                status=match.status,
                current_innings=match.current_innings,
                current_cycle=match.current_cycle,
                score=score,
                created_at=match.created_at,
            )
        )
    return response


@router.get("/{match_identifier}/balls", response_model=BallsResponse)
async def list_balls(
    match_identifier: str,
    since: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> BallsResponse:
    match = await get_match_by_identifier(session, match_identifier)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )
    result = await session.execute(
        select(Ball, Innings)
        .join(Innings, Ball.innings_id == Innings.id)
        .where(Ball.match_id == match.id, Ball.seq > since)
        .order_by(Ball.seq)
    )
    return BallsResponse(
        balls=[ball_event(ball, innings) for ball, innings in result.all()]
    )
