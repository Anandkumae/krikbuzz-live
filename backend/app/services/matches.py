from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.innings import Innings
from app.models.match import Match
from app.simulator.teams import TEAM_A, TEAM_B

DEMO_MATCH_SLUG = "demo"


def _innings_teams(match: Match, innings_number: int) -> tuple[str, str]:
    if innings_number == 1:
        return match.team_a, match.team_b
    return match.team_b, match.team_a


async def ensure_active_innings(session: AsyncSession, match: Match) -> Innings:
    if match.current_innings is None:
        match.current_innings = 1
    batting_team, bowling_team = _innings_teams(match, match.current_innings)
    statement = select(Innings).where(
        Innings.match_id == match.id,
        Innings.cycle_number == match.current_cycle,
        Innings.innings_number == match.current_innings,
    )
    innings = await session.scalar(statement.with_for_update())
    if innings is None:
        innings = Innings(
            match_id=match.id,
            innings_number=match.current_innings,
            cycle_number=match.current_cycle,
            batting_team=batting_team,
            bowling_team=bowling_team,
            status="in_progress",
        )
        session.add(innings)
        await session.flush()
    return innings


async def ensure_demo_match(session: AsyncSession) -> Match:
    statement = (
        insert(Match)
        .values(
            slug=DEMO_MATCH_SLUG,
            name="Harbor City Falcons vs Highland Vale Strikers",
            team_a=TEAM_A.name,
            team_b=TEAM_B.name,
            status="live",
            current_innings=1,
            current_cycle=1,
            last_ball_seq=0,
        )
        .on_conflict_do_nothing(index_elements=[Match.slug])
        .returning(Match.id)
    )
    await session.execute(statement)

    match = await session.scalar(
        select(Match).where(Match.slug == DEMO_MATCH_SLUG).with_for_update()
    )
    if match is None:
        raise RuntimeError("Demo match insert completed without a matching row")
    await ensure_active_innings(session, match)
    return match


async def get_match_by_identifier(
    session: AsyncSession,
    identifier: str,
) -> Match | None:
    try:
        match_id = UUID(identifier)
    except ValueError:
        return await session.scalar(select(Match).where(Match.slug == identifier))
    return await session.get(Match, match_id)
