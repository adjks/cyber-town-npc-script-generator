from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


AcquisitionMode = Literal["observed", "experienced", "heard", "inferred", "system_given"]
MemoryType = Literal[
    "episodic",
    "belief",
    "affective",
    "relationship",
    "promise",
    "secret",
    "lore_reference",
]
EpistemicStatus = Literal[
    "observed",
    "experienced",
    "heard",
    "inferred",
    "verified",
    "fabricated",
]
LifecycleStatus = Literal["active", "superseded", "retracted", "expired"]
JobStatus = Literal["pending", "processing", "completed", "retryable", "failed"]
SceneStatus = Literal["open", "closed"]
VisibilityScope = Literal["private_memory", "public_knowledge"]


class WorldEvent(BaseModel):
    event_id: str
    world_id: str
    event_type: str
    content: dict[str, object] = Field(default_factory=dict)
    occurred_at: str
    location_id: str | None = None
    participants: list[str] = Field(default_factory=list)
    observers: list[str] = Field(default_factory=list)
    truth_status: Literal["unverified", "verified", "disproven", "retconned"] = (
        "unverified"
    )
    source_turn_id: str | None = None
    raw_message_ids: list[str] = Field(default_factory=list)
    created_at: str


class NPCObservation(BaseModel):
    observation_id: str
    event_id: str
    world_id: str
    observer_npc_id: str
    acquisition_mode: AcquisitionMode
    source_actor_id: str | None = None
    perceived_content: str
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    emotion: dict[str, object] = Field(default_factory=dict)
    created_at: str


class MemoryProcessingJob(BaseModel):
    job_id: str
    world_id: str
    observation_id: str
    status: JobStatus = "pending"
    attempt_count: int = Field(default=0, ge=0)
    available_at: str
    claimed_at: str | None = None
    last_error: str | None = None
    created_at: str
    updated_at: str


class MemoryAtom(BaseModel):
    memory_id: str
    world_id: str
    npc_id: str
    memory_type: MemoryType
    content: str
    subject_id: str | None = None
    predicate: str | None = None
    object_id: str | None = None
    epistemic_status: EpistemicStatus
    source_event_id: str | None = None
    source_observation_id: str | None = None
    source_actor_id: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    importance: float = Field(ge=0.0, le=1.0)
    emotional_valence: float = Field(ge=-1.0, le=1.0)
    emotion: dict[str, object] = Field(default_factory=dict)
    visibility_scope: VisibilityScope = "private_memory"
    lifecycle_status: LifecycleStatus = "active"
    version: int = Field(default=1, ge=1)
    dedupe_key: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    created_at: str
    updated_at: str


class PerspectiveScene(BaseModel):
    scene_id: str
    world_id: str
    npc_id: str
    location_id: str | None = None
    started_at: str
    ended_at: str | None = None
    summary: str
    unresolved_threads: list[str] = Field(default_factory=list)
    evidence_memory_ids: list[str] = Field(default_factory=list)
    status: SceneStatus = "open"
    created_at: str
    updated_at: str


class AtomCandidate(BaseModel):
    memory_type: MemoryType
    content: str
    subject_id: str | None = None
    predicate: str | None = None
    object_id: str | None = None
    epistemic_status: EpistemicStatus
    source_actor_id: str | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    importance: float = Field(ge=0.0, le=1.0)
    emotional_valence: float = Field(ge=-1.0, le=1.0)
    emotion: dict[str, object] = Field(default_factory=dict)
    visibility_scope: VisibilityScope = "private_memory"
    dedupe_key: str = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _ensure_dedupe_key(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        dedupe_key = data.get("dedupe_key")
        if isinstance(dedupe_key, str) and dedupe_key.strip():
            data["dedupe_key"] = dedupe_key.strip()
            return data
        memory_type = str(data.get("memory_type", "memory"))
        content = str(data.get("content", ""))
        data["dedupe_key"] = stable_dedupe_key(memory_type, content)
        return data


def stable_dedupe_key(memory_type: str, content: str) -> str:
    normalized = " ".join(content.strip().lower().split())
    parts = re.findall(r"\w+", normalized, flags=re.UNICODE)
    slug = "-".join(parts[:12])
    if not slug:
        slug = "content"
    return f"{memory_type}:{slug}"
