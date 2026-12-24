from pydantic import BaseModel, ConfigDict, Field, field_validator


class AskMatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question must not be blank")
        return cleaned


class AskMatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
