from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ALLOWED_ACTIONS = frozenset(
    {"idle", "turn_toward", "step_back", "flinch", "nod", "shake_head", "gesture"}
)
ALLOWED_EXPRESSIONS = frozenset(
    {"neutral", "happy", "sad", "angry", "afraid", "surprised", "confused"}
)


class ReactionBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reaction_batch_id: str
    world_id: str
    source_event_id: str
    status: Literal["running", "completed", "failed"] = "running"
    observer_npc_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime

    @field_validator("created_at")
    @classmethod
    def require_aware_created_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a timezone")
        return value

    @field_validator("expires_at")
    @classmethod
    def require_aware_expires_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone")
        return value

    @model_validator(mode="after")
    def require_future_expiration(self) -> "ReactionBatch":
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must be later than created_at")
        return self


class EphemeralReaction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reaction_id: str
    reaction_batch_id: str
    npc_id: str
    action: Literal[
        "idle", "turn_toward", "step_back", "flinch", "nod", "shake_head", "gesture"
    ]
    expression: Literal[
        "neutral", "happy", "sad", "angry", "afraid", "surprised", "confused"
    ]
    bubble: str = Field(min_length=1, max_length=120)
    duration_ms: int = Field(ge=250, le=10000)
    origin: Literal["pi", "fallback"]
    status: Literal["ready", "failed"] = "ready"
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def require_aware_expires_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone")
        return value
