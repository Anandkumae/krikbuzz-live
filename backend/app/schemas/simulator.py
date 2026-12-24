from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.ball import BallBroadcast

SimulateAction = Literal["step", "start", "stop", "status"]
SimulateStatus = Literal["completed", "started", "stopped", "idle", "running"]


class SimulateRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"action": "step"}},
    )

    action: SimulateAction = "step"


class SimulateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: str
    action: SimulateAction
    status: SimulateStatus
    seq: int | None = None
    ball: BallBroadcast | None = None
    message: str
