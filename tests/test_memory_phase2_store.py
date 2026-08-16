from pathlib import Path
import sqlite3

import pytest
from pydantic import ValidationError

from backend.memory.phase2_models import (
    AtomCandidate,
    MemoryAtom,
    MemoryProcessingJob,
    NPCObservation,
    PerspectiveScene,
    WorldEvent,
)
from backend.memory.store import MemoryStore


def test_phase2_models_accept_valid_records_and_reject_invalid_values():
    event = WorldEvent(
        event_id="event-1",
        world_id="world-1",
        event_type="dialogue",
        occurred_at="2026-08-16T00:00:00Z",
        participants=["player-1", "npc-1"],
        raw_message_ids=["msg-1"],
        created_at="2026-08-16T00:00:01Z",
    )
    observation = NPCObservation(
        observation_id="obs-1",
        world_id="world-1",
        observer_npc_id="npc-1",
        event_id="event-1",
        acquisition_mode="heard",
        perceived_content="The kiosk closed early.",
        created_at="2026-08-16T00:00:00Z",
    )
    job = MemoryProcessingJob(
        job_id="job-1",
        world_id="world-1",
        observation_id="obs-1",
        available_at="2026-08-16T00:00:00Z",
        created_at="2026-08-16T00:00:00Z",
        updated_at="2026-08-16T00:00:00Z",
    )
    atom = MemoryAtom(
        memory_id="atom-1",
        world_id="world-1",
        npc_id="npc-1",
        memory_type="episodic",
        epistemic_status="heard",
        content="Heard the kiosk closed early.",
        confidence=0.7,
        importance=0.4,
        emotional_valence=-0.2,
        created_at="2026-08-16T00:01:00Z",
        updated_at="2026-08-16T00:01:00Z",
    )
    scene = PerspectiveScene(
        scene_id="scene-1",
        world_id="world-1",
        npc_id="npc-1",
        started_at="2026-08-16T00:00:00Z",
        summary="The NPC heard the kiosk closed early.",
        evidence_memory_ids=["atom-1"],
        created_at="2026-08-16T00:02:00Z",
        updated_at="2026-08-16T00:02:00Z",
    )
    candidate = AtomCandidate(
        memory_type="belief",
        epistemic_status="inferred",
        content="The kiosk may close early on rainy nights.",
        confidence=0.6,
        importance=0.3,
        emotional_valence=0.1,
    )

    assert event.content == {}
    assert event.participants == ["player-1", "npc-1"]
    assert observation.acquisition_mode == "heard"
    assert observation.emotion == {}
    assert job.status == "pending"
    assert job.attempt_count == 0
    assert atom.lifecycle_status == "active"
    assert atom.version == 1
    assert atom.visibility_scope == "private_memory"
    assert scene.status == "open"
    assert scene.unresolved_threads == []
    assert scene.evidence_memory_ids == ["atom-1"]
    assert candidate.visibility_scope == "private_memory"

    with pytest.raises(ValidationError):
        NPCObservation(
            observation_id="obs-2",
            world_id="world-1",
            observer_npc_id="npc-1",
            event_id="event-1",
            acquisition_mode="guessed",
            perceived_content="The kiosk closed early.",
            created_at="2026-08-16T00:00:00Z",
        )

    with pytest.raises(ValidationError):
        MemoryAtom(
            memory_id="atom-2",
            world_id="world-1",
            npc_id="npc-1",
            memory_type="episodic",
            epistemic_status="heard",
            content="Impossible confidence.",
            confidence=1.1,
            importance=0.4,
            emotional_valence=0.0,
            created_at="2026-08-16T00:01:00Z",
            updated_at="2026-08-16T00:01:00Z",
        )


def test_phase2_schema_creates_memory_tables(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", 10)

    with sqlite3.connect(store.sqlite_path) as connection:
        rows = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
              AND name IN (
                  'world_events',
                  'npc_observations',
                  'memory_processing_jobs',
                  'memory_atoms',
                  'perspective_scenes'
              )
            """
        ).fetchall()

    assert {row[0] for row in rows} == {
        "world_events",
        "npc_observations",
        "memory_processing_jobs",
        "memory_atoms",
        "perspective_scenes",
    }


def test_phase2_processing_jobs_reject_missing_observation_id(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", 10)

    with pytest.raises(sqlite3.IntegrityError):
        with store._connect() as connection:
            connection.execute(
                """
                INSERT INTO memory_processing_jobs
                    (job_id, world_id, observation_id)
                VALUES (?, ?, ?)
                """,
                ("job-missing-observation", "world-1", "missing-observation"),
            )
