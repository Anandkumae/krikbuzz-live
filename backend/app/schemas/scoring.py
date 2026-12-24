from pydantic import BaseModel, ConfigDict


class BatterStatistics(BaseModel):
    batter: str
    runs: int
    balls_faced: int
    fours: int
    sixes: int


class BowlerStatistics(BaseModel):
    bowler: str
    runs_conceded: int
    legal_balls: int
    wickets: int


class InningsScorecard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    innings_number: int
    cycle_number: int
    batting_team: str
    bowling_team: str
    runs: int
    wickets: int
    legal_balls: int
    overs: str
    run_rate: float
    extras: int
    extras_by_type: dict[str, int]
    current_over_number: int
    current_over_runs: int
    batters: list[BatterStatistics]
    bowlers: list[BowlerStatistics]
