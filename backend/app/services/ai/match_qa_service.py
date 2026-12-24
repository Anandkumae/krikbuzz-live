import json
import logging
import re
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ball import Ball
from app.models.innings import Innings
from app.models.match import Match
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderError,
    AIProviderTimeoutError,
)
from app.services.ai.prompts import MATCH_QA_SYSTEM_PROMPT
from app.services.matches import get_match_by_identifier
from app.services.scoring import BOWLER_CREDITED_DISMISSALS, score_innings

logger = logging.getLogger(__name__)

INSUFFICIENT_DATA_MESSAGE = (
    "I don't have enough verified match data to answer that question."
)

NUMBER_PATTERN = re.compile(r"\b\d+(?:\.\d+)?\b")


class QuestionCategory(StrEnum):
    TOP_SCORER = "top_scorer"
    MOST_WICKETS = "most_wickets"
    BATTER_RUNS = "batter_runs"
    CURRENT_SCORE = "current_score"
    CURRENT_RUN_RATE = "current_run_rate"
    WICKETS_FALLEN = "wickets_fallen"
    PREVIOUS_OVER = "previous_over"
    LATEST_BALL = "latest_ball"
    CURRENT_BOWLER = "current_bowler"
    UNSUPPORTED = "unsupported"


class AskMatchNotFoundError(Exception):
    """Raised when the requested match identifier does not exist."""


class AskMatchResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    category: QuestionCategory
    grounded: bool
    used_llm: bool = False


class ClassifiedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: QuestionCategory
    batter_query: str | None = None


_BATTER_RUNS_PATTERNS = (
    re.compile(
        r"how many runs\s+(?:has|did|does)\s+([a-z][a-z\s'.-]{1,80}?)\s+(?:score|scored|made|make)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:runs|score)\s+(?:scored\s+)?by\s+([a-z][a-z\s'.-]{1,80})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"what\s+is\s+([a-z][a-z\s'.-]{1,80}?)(?:'s|’s)\s+score\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"how many runs\s+(?:is|are)\s+([a-z][a-z\s'.-]{1,80}?)\s+on\b",
        re.IGNORECASE,
    ),
)


def classify_question(question: str) -> ClassifiedQuestion:
    """Deterministically classify a question into one of the supported categories."""
    cleaned = " ".join(question.strip().split())
    lowered = cleaned.lower().rstrip("?!.")

    if not lowered:
        return ClassifiedQuestion(category=QuestionCategory.UNSUPPORTED)

    if any(
        phrase in lowered
        for phrase in (
            "top scorer",
            "highest scorer",
            "leading scorer",
            "highest run scorer",
            "leading run scorer",
            "most runs",
            "top run scorer",
            "who scored the most",
            "who has scored the most",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.TOP_SCORER)

    if any(
        phrase in lowered
        for phrase in (
            "most wickets",
            "highest wicket",
            "top wicket",
            "leading wicket",
            "best bowler",
            "who took the most wickets",
            "who has taken the most wickets",
            "who has the most wickets",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.MOST_WICKETS)

    for pattern in _BATTER_RUNS_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            candidate = match.group(1).strip(" ?!.,'\"")
            if candidate and candidate.lower() not in (
                "the team",
                "team",
                "match",
                "current",
                "they",
            ):
                return ClassifiedQuestion(
                    category=QuestionCategory.BATTER_RUNS,
                    batter_query=candidate,
                )

    if any(
        phrase in lowered
        for phrase in (
            "current run rate",
            "run rate",
            "crr",
            "scoring rate",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.CURRENT_RUN_RATE)

    if any(
        phrase in lowered
        for phrase in (
            "how many wickets",
            "wickets have fallen",
            "wickets fallen",
            "wickets down",
            "wickets lost",
            "total wickets",
            "wicket count",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.WICKETS_FALLEN)

    if any(
        phrase in lowered
        for phrase in (
            "previous over",
            "last over",
            "prior over",
            "what happened in the last over",
            "what happened in the previous over",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.PREVIOUS_OVER)

    if any(
        phrase in lowered
        for phrase in (
            "latest ball",
            "last ball",
            "most recent ball",
            "most recent delivery",
            "latest delivery",
            "last delivery",
            "what just happened",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.LATEST_BALL)

    if any(
        phrase in lowered
        for phrase in (
            "currently bowling",
            "current bowler",
            "who is bowling",
            "which bowler is bowling",
            "bowler bowling",
        )
    ):
        return ClassifiedQuestion(category=QuestionCategory.CURRENT_BOWLER)

    if any(
        phrase in lowered
        for phrase in (
            "current score",
            "what is the score",
            "score now",
            "match score",
            "team score",
            "total score",
            "what's the score",
            "whats the score",
            "live score",
        )
    ) or lowered == "score":
        return ClassifiedQuestion(category=QuestionCategory.CURRENT_SCORE)

    return ClassifiedQuestion(category=QuestionCategory.UNSUPPORTED)


def _normalize_number(raw: str) -> str:
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        return raw
    normalized = format(dec.normalize(), "f")
    return normalized if normalized != "-0" else "0"


def collect_verified_numbers(value: Any, *, key: str | None = None) -> set[str]:
    """Recursively collect numeric values that exist in verified fact data.

    Booleans are excluded. Dotted cricket notation fields like 'overs' and
    'over_ball' contribute both the dotted form and their integer parts.
    """
    numbers: set[str] = set()
    if isinstance(value, bool) or value is None:
        return numbers
    if isinstance(value, (int, float, Decimal)):
        numbers.add(_normalize_number(str(value)))
        return numbers
    if isinstance(value, str):
        if key in ("overs", "over_ball"):
            for token in NUMBER_PATTERN.findall(value):
                numbers.add(_normalize_number(token))
                if "." in token:
                    for part in token.split("."):
                        numbers.add(_normalize_number(part))
        return numbers
    if isinstance(value, dict):
        for k, v in value.items():
            numbers.update(collect_verified_numbers(v, key=str(k)))
        return numbers
    if isinstance(value, (list, tuple)):
        for item in value:
            numbers.update(collect_verified_numbers(item, key=key))
        return numbers
    return numbers


def validate_answer_numbers(answer: str, facts: dict[str, Any]) -> bool:
    """Return True iff every numeric claim in the LLM answer is present in facts."""
    allowed = collect_verified_numbers(facts)
    found = NUMBER_PATTERN.findall(answer)
    for token in found:
        if _normalize_number(token) not in allowed:
            logger.warning(
                "Numeric hallucination detected in Ask the Match response: "
                "unverified number %r not in allowed set %s",
                token,
                sorted(allowed),
            )
            return False
    return True


async def _get_active_innings_for_qa(
    session: AsyncSession,
    match: Match,
) -> Innings | None:
    if match.current_innings is None:
        return None
    innings = await session.scalar(
        select(Innings).where(
            Innings.match_id == match.id,
            Innings.cycle_number == match.current_cycle,
            Innings.innings_number == match.current_innings,
        )
    )
    return innings


async def _count_innings_balls(
    session: AsyncSession,
    innings_id: UUID,
) -> int:
    count = await session.scalar(
        select(func.count(Ball.id)).where(Ball.innings_id == innings_id)
    )
    return int(count or 0)


async def _resolve_batter_name(
    session: AsyncSession,
    *,
    innings_id: UUID,
    batter_query: str,
) -> str | None:
    normalized_query = " ".join(batter_query.lower().split())
    batters = (
        await session.scalars(
            select(Ball.batter)
            .where(Ball.innings_id == innings_id)
            .distinct()
            .order_by(Ball.batter)
        )
    ).all()
    if not batters:
        return None

    exact_matches = [b for b in batters if b.lower() == normalized_query]
    if exact_matches:
        return exact_matches[0]

    query_tokens = normalized_query.split()
    partial_matches = [
        b
        for b in batters
        if normalized_query in b.lower()
        or any(token == part.lower() for token in query_tokens for part in b.split())
    ]
    if len(partial_matches) == 1:
        return partial_matches[0]
    return None


async def retrieve_match_facts(
    session: AsyncSession,
    *,
    match: Match,
    classified: ClassifiedQuestion,
) -> dict[str, Any] | None:
    """Execute predefined, parameterized SQLAlchemy queries for supported questions.

    Returns None when the database lacks enough verified data to answer.
    """
    if classified.category == QuestionCategory.UNSUPPORTED:
        return None

    innings = await _get_active_innings_for_qa(session, match)
    if innings is None:
        return None

    ball_count = await _count_innings_balls(session, innings.id)
    if ball_count == 0:
        return None

    if classified.category == QuestionCategory.TOP_SCORER:
        batter_faced = case(
            (or_(Ball.extra_type.is_(None), Ball.extra_type != "wide"), 1),
            else_=0,
        )
        rows = (
            await session.execute(
                select(
                    Ball.batter,
                    func.coalesce(func.sum(Ball.batter_runs), 0).label("runs"),
                    func.coalesce(func.sum(batter_faced), 0).label("balls_faced"),
                    func.coalesce(
                        func.sum(case((Ball.batter_runs == 4, 1), else_=0)), 0
                    ).label("fours"),
                    func.coalesce(
                        func.sum(case((Ball.batter_runs == 6, 1), else_=0)), 0
                    ).label("sixes"),
                )
                .where(Ball.innings_id == innings.id)
                .group_by(Ball.batter)
                .order_by(func.sum(Ball.batter_runs).desc(), Ball.batter.asc())
            )
        ).all()
        if not rows:
            return None
        max_runs = int(rows[0][1])
        leaders = [
            {
                "batter": row[0],
                "runs": int(row[1]),
                "balls_faced": int(row[2]),
                "fours": int(row[3]),
                "sixes": int(row[4]),
            }
            for row in rows
            if int(row[1]) == max_runs
        ]
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "batting_team": innings.batting_team,
            "top_scorers": leaders,
        }

    if classified.category == QuestionCategory.MOST_WICKETS:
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
        bowler_extras = case(
            (Ball.extra_type.in_(("bye", "leg_bye")), 0),
            else_=Ball.extras,
        )
        rows = (
            await session.execute(
                select(
                    Ball.bowler,
                    func.coalesce(func.sum(bowler_wicket), 0).label("wickets"),
                    func.coalesce(
                        func.sum(Ball.batter_runs + bowler_extras), 0
                    ).label("runs_conceded"),
                    func.coalesce(
                        func.sum(case((Ball.is_legal.is_(True), 1), else_=0)), 0
                    ).label("legal_balls"),
                )
                .where(Ball.innings_id == innings.id)
                .group_by(Ball.bowler)
                .order_by(
                    func.sum(bowler_wicket).desc(),
                    func.sum(Ball.batter_runs + bowler_extras).asc(),
                    Ball.bowler.asc(),
                )
            )
        ).all()
        if not rows:
            return None
        max_wickets = int(rows[0][1])
        if max_wickets == 0:
            return {
                "category": classified.category.value,
                "innings_number": innings.innings_number,
                "bowling_team": innings.bowling_team,
                "wickets": 0,
                "leaders": [],
                "note": "No bowler has taken a wicket yet in the current innings.",
            }
        leaders = [
            {
                "bowler": row[0],
                "wickets": int(row[1]),
                "runs_conceded": int(row[2]),
                "legal_balls": int(row[3]),
            }
            for row in rows
            if int(row[1]) == max_wickets
        ]
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "bowling_team": innings.bowling_team,
            "highest_wicket_takers": leaders,
        }

    if classified.category == QuestionCategory.BATTER_RUNS:
        if not classified.batter_query:
            return None
        batter_name = await _resolve_batter_name(
            session,
            innings_id=innings.id,
            batter_query=classified.batter_query,
        )
        if batter_name is None:
            return None
        batter_faced = case(
            (or_(Ball.extra_type.is_(None), Ball.extra_type != "wide"), 1),
            else_=0,
        )
        row = (
            await session.execute(
                select(
                    func.coalesce(func.sum(Ball.batter_runs), 0),
                    func.coalesce(func.sum(batter_faced), 0),
                    func.coalesce(
                        func.sum(case((Ball.batter_runs == 4, 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((Ball.batter_runs == 6, 1), else_=0)), 0
                    ),
                ).where(
                    Ball.innings_id == innings.id,
                    Ball.batter == batter_name,
                )
            )
        ).one()
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "batter": batter_name,
            "runs": int(row[0]),
            "balls_faced": int(row[1]),
            "fours": int(row[2]),
            "sixes": int(row[3]),
        }

    if classified.category in (
        QuestionCategory.CURRENT_SCORE,
        QuestionCategory.CURRENT_RUN_RATE,
        QuestionCategory.WICKETS_FALLEN,
    ):
        scorecard = await score_innings(session, innings)
        if (
            classified.category == QuestionCategory.CURRENT_RUN_RATE
            and scorecard.legal_balls == 0
        ):
            return None
        if classified.category == QuestionCategory.CURRENT_SCORE:
            return {
                "category": classified.category.value,
                "innings_number": scorecard.innings_number,
                "batting_team": scorecard.batting_team,
                "bowling_team": scorecard.bowling_team,
                "runs": scorecard.runs,
                "wickets": scorecard.wickets,
                "overs": scorecard.overs,
                "extras": scorecard.extras,
            }
        if classified.category == QuestionCategory.CURRENT_RUN_RATE:
            return {
                "category": classified.category.value,
                "innings_number": scorecard.innings_number,
                "batting_team": scorecard.batting_team,
                "runs": scorecard.runs,
                "overs": scorecard.overs,
                "run_rate": scorecard.run_rate,
            }
        return {
            "category": classified.category.value,
            "innings_number": scorecard.innings_number,
            "batting_team": scorecard.batting_team,
            "wickets": scorecard.wickets,
            "overs": scorecard.overs,
        }

    if classified.category == QuestionCategory.PREVIOUS_OVER:
        max_over = await session.scalar(
            select(func.max(Ball.over_number)).where(Ball.innings_id == innings.id)
        )
        if max_over is None or int(max_over) <= 1:
            return None
        previous_over_number = int(max_over) - 1
        balls = (
            await session.scalars(
                select(Ball)
                .where(
                    Ball.innings_id == innings.id,
                    Ball.over_number == previous_over_number,
                )
                .order_by(Ball.seq.asc())
            )
        ).all()
        if not balls:
            return None
        total_runs = sum(b.total_runs for b in balls)
        wickets = sum(1 for b in balls if b.is_wicket)
        extras = sum(b.extras for b in balls)
        legal_balls = sum(1 for b in balls if b.is_legal)
        bowlers = list(dict.fromkeys(b.bowler for b in balls))
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "over_number": previous_over_number,
            "bowlers": bowlers,
            "total_runs": total_runs,
            "wickets": wickets,
            "extras": extras,
            "legal_balls": legal_balls,
            "deliveries": [
                {
                    "over_ball": f"{b.over_number - 1}.{b.ball_number}",
                    "batter": b.batter,
                    "bowler": b.bowler,
                    "total_runs": b.total_runs,
                    "extra_type": b.extra_type,
                    "is_wicket": b.is_wicket,
                    "dismissal_type": b.dismissal_type,
                }
                for b in balls
            ],
        }

    if classified.category == QuestionCategory.LATEST_BALL:
        latest = await session.scalar(
            select(Ball)
            .where(Ball.innings_id == innings.id)
            .order_by(Ball.seq.desc())
            .limit(1)
        )
        if latest is None:
            return None
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "over_ball": f"{latest.over_number - 1}.{latest.ball_number}",
            "batter": latest.batter,
            "bowler": latest.bowler,
            "batter_runs": latest.batter_runs,
            "extras": latest.extras,
            "total_runs": latest.total_runs,
            "extra_type": latest.extra_type,
            "is_wicket": latest.is_wicket,
            "dismissal_type": latest.dismissal_type,
        }

    if classified.category == QuestionCategory.CURRENT_BOWLER:
        latest = await session.scalar(
            select(Ball)
            .where(Ball.innings_id == innings.id)
            .order_by(Ball.seq.desc())
            .limit(1)
        )
        if latest is None:
            return None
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
        row = (
            await session.execute(
                select(
                    func.coalesce(func.sum(Ball.batter_runs + bowler_extras), 0),
                    func.coalesce(
                        func.sum(case((Ball.is_legal.is_(True), 1), else_=0)), 0
                    ),
                    func.coalesce(func.sum(bowler_wicket), 0),
                ).where(
                    Ball.innings_id == innings.id,
                    Ball.bowler == latest.bowler,
                )
            )
        ).one()
        return {
            "category": classified.category.value,
            "innings_number": innings.innings_number,
            "bowler": latest.bowler,
            "over_number": latest.over_number,
            "runs_conceded": int(row[0]),
            "legal_balls": int(row[1]),
            "wickets": int(row[2]),
        }

    return None


class MatchQAService:
    """Grounded Ask the Match service preventing LLM hallucinations."""

    def __init__(
        self,
        provider: AIProvider | None,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = timeout_seconds

    async def ask(
        self,
        session: AsyncSession,
        *,
        match_identifier: str,
        question: str,
    ) -> AskMatchResult:
        match = await get_match_by_identifier(session, match_identifier)
        if match is None:
            raise AskMatchNotFoundError(f"Match {match_identifier!r} not found")

        classified = classify_question(question)
        if classified.category == QuestionCategory.UNSUPPORTED:
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=True,
                used_llm=False,
            )

        facts = await retrieve_match_facts(
            session,
            match=match,
            classified=classified,
        )
        if facts is None:
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=True,
                used_llm=False,
            )

        if self.provider is None:
            logger.warning("Ask the Match called without a configured AI provider")
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=True,
                used_llm=False,
            )

        user_prompt = (
            f"Question: {question.strip()}\n\n"
            "Verified match data (use ONLY these facts):\n"
            f"{json.dumps(facts, sort_keys=True)}"
        )

        try:
            response = await self.provider.generate_text(
                system_prompt=MATCH_QA_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                temperature=0.0,
                max_output_tokens=200,
                timeout_seconds=self.timeout_seconds,
            )
        except (AIProviderTimeoutError, AIProviderError) as exc:
            logger.warning(
                "Ask the Match provider failure for match %s (%s): %s",
                match_identifier,
                classified.category.value,
                exc,
            )
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=True,
                used_llm=True,
            )
        except Exception:
            logger.exception(
                "Unexpected Ask the Match error for match %s",
                match_identifier,
            )
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=True,
                used_llm=True,
            )

        answer = " ".join(response.text.strip().split())
        if not answer or not validate_answer_numbers(answer, facts):
            return AskMatchResult(
                answer=INSUFFICIENT_DATA_MESSAGE,
                category=classified.category,
                grounded=False,
                used_llm=True,
            )

        return AskMatchResult(
            answer=answer,
            category=classified.category,
            grounded=True,
            used_llm=True,
        )
