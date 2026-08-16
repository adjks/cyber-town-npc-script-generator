from pathlib import Path
import sqlite3

import pytest
from pydantic import ValidationError

from backend.memory.phase2_models import MemoryAtom, NPCObservation
from backend.memory.store import MemoryStore


def test_phase2_models_accept_valid_records_and_reject_invalid_enum_values():
    observation = NPCObservation(
        observation_id="obs-1",
        world_id="world-1",
        observer_npc_id="npc-1",
        event_id="event-1",
        acquisition_mode="heard",
        perceived_content="The kiosk closed early.",
        created_at="2026-08-16T00:00:00Z",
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

    assert observation.acquisition_mode == "heard"
    assert atom.lifecycle_status == "active"
    assert atom.version == 1
    assert atom.visibility == "private_memory"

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
