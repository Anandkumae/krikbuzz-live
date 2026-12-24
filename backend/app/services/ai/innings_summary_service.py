import json
import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ball import Ball
from app.models.innings import Innings
from app.models.innings_summary import InningsSummary
from app.services.ai.base_provider import (
    AIProvider,
    AIProviderError,
    AIProviderTimeoutError,
)
from app.services.ai.match_qa_service import validate_answer_numbers
from app.services.scoring import score_innings

logger = logging.getLogger(__name__)

INNINGS_SUMMARY_SYSTEM_PROMPT = """You are a factual cricket analyst summarizing a completed innings.

STRICT RULES:
1. Base all statements ONLY on the JSON innings facts provided.
2. Produce EXACTLY 3 concise, factual highlight bullet strings.
3. Never invent player stats, partnerships, pitch notes, or numbers not present in the JSON facts.
4. Respond ONLY with valid JSON in this exact schema:
{"highlights": ["highlight 1", "highlight 2", "highlight 3"]}
"""


class _SummaryLLMPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    highlights: list[str] = Field(min_length=3, max_length=3)


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


async def build_innings_facts(
    session: AsyncSession,
    innings: Innings,
) -> dict[str, Any] | None:
    ball_count = await session.scalar(
        select(func.count(Ball.id)).where(Ball.innings_id == innings.id)
    )
    if not ball_count:
        return None

    scorecard = await score_innings(session, innings)
    fours = sum(b.fours for b in scorecard.batters)
    sixes = sum(b.sixes for b in scorecard.batters)

    return {
        "innings_number": scorecard.innings_number,
        "cycle_number": scorecard.cycle_number,
        "batting_team": scorecard.batting_team,
        "bowling_team": scorecard.bowling_team,
        "runs": scorecard.runs,
        "wickets": scorecard.wickets,
        "overs": scorecard.overs,
        "run_rate": scorecard.run_rate,
        "extras": scorecard.extras,
        "total_fours": fours,
        "total_sixes": sixes,
        "top_batters": [b.model_dump() for b in scorecard.batters[:3]],
        "top_bowlers": [b.model_dump() for b in scorecard.bowlers[:3]],
    }


def build_fallback_highlights(facts: dict[str, Any]) -> list[str]:
    team = facts["batting_team"]
    score_line = f"{facts['runs']}/{facts['wickets']} in {facts['overs']} overs"
    highlight_1 = f"{team} finished on {score_line} at a run rate of {facts['run_rate']}."

    top_batters = facts.get("top_batters") or []
    if top_batters:
        top = top_batters[0]
        highlight_2 = (
            f"Top scorer: {top['batter']} with {top['runs']} runs "
            f"off {top['balls_faced']} balls ({top['fours']} fours, {top['sixes']} sixes)."
        )
    else:
        highlight_2 = (
            f"The innings featured {facts['total_fours']} fours and {facts['total_sixes']} sixes."
        )

    top_bowlers = facts.get("top_bowlers") or []
    if top_bowlers and top_bowlers[0]["wickets"] > 0:
        b = top_bowlers[0]
        highlight_3 = (
            f"Leading wicket-taker: {b['bowler']} with {b['wickets']} wicket(s) "
            f"for {b['runs_conceded']} runs."
        )
    else:
        highlight_3 = f"Extras conceded totaled {facts['extras']} runs."

    return [highlight_1, highlight_2, highlight_3]


class InningsSummaryService:
    """Generates, validates, and persists 3-highlight innings summaries."""

    def __init__(
        self,
        provider: AIProvider | None,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        self.provider = provider
        self.timeout_seconds = timeout_seconds

    async def generate_and_store(
        self,
        session: AsyncSession,
        *,
        innings: Innings,
    ) -> InningsSummary | None:
        existing = await session.scalar(
            select(InningsSummary).where(InningsSummary.innings_id == innings.id)
        )
        if existing is not None:
            return existing

        facts = await build_innings_facts(session, innings)
        if facts is None:
            return None

        score_line = f"{facts['runs']}/{facts['wickets']} ({facts['overs']} ov)"
        highlights: list[str]
        source: str
        model: str | None = None
        last_error: str | None = None

        if self.provider is None:
            highlights = build_fallback_highlights(facts)
            source = "fallback"
            last_error = "AI provider is not configured"
        else:
            user_prompt = (
                "Generate exactly 3 factual highlights using ONLY these innings facts:\n"
                f"{json.dumps(facts, sort_keys=True)}"
            )
            try:
                response = await self.provider.generate_text(
                    system_prompt=INNINGS_SUMMARY_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    temperature=0.1,
                    max_output_tokens=300,
                    timeout_seconds=self.timeout_seconds,
                    json_mode=True,
                )
                parsed = _SummaryLLMPayload.model_validate_json(
                    _strip_json_fences(response.text)
                )
                cleaned = [" ".join(h.strip().split()) for h in parsed.highlights]
                if any(not h for h in cleaned):
                    raise ValueError("Empty highlight string returned")
                if not all(validate_answer_numbers(h, facts) for h in cleaned):
                    raise ValueError("Ungrounded numeric claim in innings summary")
                highlights = cleaned
                source = "ai"
                model = response.model
            except (AIProviderTimeoutError, AIProviderError, ValidationError, ValueError) as exc:
                last_error = str(exc)[:500]
                logger.warning(
                    "Innings summary generation failed for innings %s; using fallback: %s",
                    innings.id,
                    last_error,
                )
                highlights = build_fallback_highlights(facts)
                source = "fallback"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"[:500]
                logger.exception(
                    "Unexpected innings summary error for innings %s; using fallback",
                    innings.id,
                )
                highlights = build_fallback_highlights(facts)
                source = "fallback"

        stmt = (
            insert(InningsSummary)
            .values(
                match_id=innings.match_id,
                innings_id=innings.id,
                innings_number=innings.innings_number,
                cycle_number=innings.cycle_number,
                batting_team=innings.batting_team,
                bowling_team=innings.bowling_team,
                score_line=score_line,
                highlights=highlights,
                facts=facts,
                source=source,
                model=model,
                last_error=last_error,
            )
            .on_conflict_do_nothing(index_elements=[InningsSummary.innings_id])
            .returning(InningsSummary)
        )
        inserted = (await session.scalars(stmt)).first()
        if inserted is not None:
            return inserted
        return await session.scalar(
            select(InningsSummary).where(InningsSummary.innings_id == innings.id)
        )
