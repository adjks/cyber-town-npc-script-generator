from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


ALLOWED_ACTIONS = frozenset(
    {"idle", "turn_toward", "step_back", "flinch", "nod", "shake_head", "gesture"}
)
ALLOWED_EXPRESSIONS = frozenset(
    {"neutral", "happy", "sad", "angry", "afraid", "surprised", "confused"}
)


class ReactionBatch(BaseModel):
    reaction_batch_id: str
    world_id: str
    source_event_id: str
    status: Literal["running", "completed", "failed"] = "running"
    observer_npc_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EphemeralReaction(BaseModel):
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
    expires_at: float
