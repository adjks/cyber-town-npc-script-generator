from math import isfinite

from pydantic import BaseModel, Field, field_validator


class SceneBlackboard(BaseModel):
    current_topic: str | None = None
    immediate_goal: str | None = None
    current_intention: str | None = None
    emotions: dict[str, float] = Field(default_factory=dict)
    recent_actions: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)

    @field_validator("recent_actions")
    @classmethod
    def limit_recent_actions(cls, value: list[str]) -> list[str]:
        return value[-5:]

    @field_validator("unresolved_questions")
    @classmethod
    def limit_unresolved_questions(cls, value: list[str]) -> list[str]:
        return value[-3:]

    @field_validator("emotions")
    @classmethod
    def require_finite_emotions(cls, value: dict[str, float]) -> dict[str, float]:
        if not all(isfinite(emotion) for emotion in value.values()):
            raise ValueError("emotion values must be finite")
        return value
