from pydantic import BaseModel, ConfigDict

from app.schemas.ball import BallRead


class BallsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    balls: list[BallRead]
