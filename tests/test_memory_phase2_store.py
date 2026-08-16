import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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
    assert job.claimed_at is None
    assert atom.lifecycle_status == "active"
    assert atom.version == 1
    assert atom.visibility_scope == "private_memory"
    assert scene.status == "open"
    assert scene.unresolved_threads == []
    assert scene.evidence_memory_ids == ["atom-1"]
    assert candidate.visibility_scope == "private_memory"
    assert candidate.dedupe_key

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


def _record_sample_observation(store: MemoryStore, *, npc_id: str = "SV001"):
    return store.record_observation(
        world_id="world-a",
        npc_id=npc_id,
        event_type="dialogue_turn",
        content={"player_message": "I saw a drone."},
        occurred_at="2026-08-16T00:00:00Z",
        location_id="kiosk",
        participants=["player-a", npc_id],
        acquisition_mode="experienced",
        source_actor_id="player-a",
        perceived_content="The player said they saw a drone.",
        confidence=0.8,
        emotion={"curiosity": 0.4},
        source_turn_id="turn-1",
        raw_message_ids=["msg-1"],
    )


def _make_job_available(store: MemoryStore, job_id: str) -> None:
    with store._connect() as connection:
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?, created_at = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (
                "2026-08-16T00:00:00+00:00",
                "2026-08-16T00:00:00+00:00",
                "2026-08-16T00:00:00+00:00",
                job_id,
            ),
        )


def test_record_observation_enqueues_scoped_job(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)

    event, observation, job = _record_sample_observation(store)

    assert observation.event_id == event.event_id
    assert observation.world_id == "world-a"
    assert observation.observer_npc_id == "SV001"
    assert observation.perceived_content == "The player said they saw a drone."
    assert observation.emotion == {"curiosity": 0.4}
    assert job.world_id == "world-a"
    assert job.observation_id == observation.observation_id
    assert job.status == "pending"
    assert job.attempt_count == 0
    assert store.get_observation("world-a", "SV001", observation.observation_id) == observation
    assert store.get_observation("world-a", "SV002", observation.observation_id) is None
    assert store.get_observation("world-b", "SV001", observation.observation_id) is None

    with sqlite3.connect(store.sqlite_path) as connection:
        row = connection.execute(
            "SELECT content_json, participants_json, raw_message_ids_json FROM world_events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
    assert row is not None
    assert json.loads(row[0]) == {"player_message": "I saw a drone."}
    assert json.loads(row[1]) == ["player-a", "SV001"]
    assert json.loads(row[2]) == ["msg-1"]


def test_record_observation_persists_direct_observers_and_round_trips(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db", short_limit=5)
    event, _, _ = store.record_observation(
        world_id="world-a", npc_id="npc-a", observers=["npc-a", "npc-b"],
        event_type="noise", acquisition_mode="observed", perceived_content="boom",
    )
    loaded = store.get_world_event("world-a", event.event_id)
    assert event.observers == ["npc-a", "npc-b"]
    assert loaded is not None and loaded.observers == ["npc-a", "npc-b"]


def test_record_observation_defaults_observers_to_observer_npc(tmp_path: Path):
    store = MemoryStore(tmp_path / "memory.db", short_limit=5)
    event, _, _ = store.record_observation(
        world_id="world-a", npc_id="npc-a", event_type="noise",
        acquisition_mode="observed", perceived_content="boom",
    )
    assert event.observers == ["npc-a"]


def test_legacy_world_events_table_gets_observers_column(tmp_path: Path):
    db = tmp_path / "legacy.db"
    connection = sqlite3.connect(db)
    connection.execute("""CREATE TABLE world_events (
        event_id TEXT PRIMARY KEY, world_id TEXT NOT NULL, event_type TEXT NOT NULL,
        content_json TEXT NOT NULL DEFAULT '{}', occurred_at TEXT NOT NULL,
        location_id TEXT, participants_json TEXT NOT NULL DEFAULT '[]',
        truth_status TEXT NOT NULL DEFAULT 'unverified', source_turn_id TEXT,
        raw_message_ids_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
    )""")
    connection.execute("INSERT INTO world_events(event_id, world_id, event_type, occurred_at, created_at) VALUES ('e','w','x','2026-01-01','2026-01-01')")
    connection.commit(); connection.close()
    store = MemoryStore(db, short_limit=5)
    columns = {row[1] for row in sqlite3.connect(db).execute("PRAGMA table_info(world_events)")}
    assert "observers_json" in columns
    assert store.get_world_event("w", "e").observers == []
def test_record_observation_stores_job_times_as_utc_iso_strings(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)

    event, observation, job = store.record_observation(
        world_id="world-a",
        npc_id="SV001",
        event_type="dialogue_turn",
        acquisition_mode="heard",
        perceived_content="A vendor mentioned a late delivery.",
    )

    assert "T" in event.occurred_at
    assert event.occurred_at.endswith("+00:00")
    assert event.created_at.endswith("+00:00")
    assert observation.created_at.endswith("+00:00")
    assert job.available_at.endswith("+00:00")
    assert job.created_at.endswith("+00:00")
    assert job.updated_at.endswith("+00:00")


def test_claim_next_job_claims_oldest_available_once_and_skips_future_jobs(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, future_job = _record_sample_observation(store, npc_id="SV001")
    _, _, older_job = _record_sample_observation(store, npc_id="SV002")
    _, _, newer_job = _record_sample_observation(store, npc_id="SV003")

    with store._connect() as connection:
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?, created_at = ?
            WHERE job_id = ?
            """,
            (
                "2099-01-01T00:00:00+00:00",
                "2026-08-16T00:00:00+00:00",
                future_job.job_id,
            ),
        )
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?, created_at = ?
            WHERE job_id = ?
            """,
            (
                "2026-08-16T00:00:00+00:00",
                "2026-08-16T00:00:00+00:00",
                older_job.job_id,
            ),
        )
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?, created_at = ?
            WHERE job_id = ?
            """,
            (
                "2026-08-16T00:00:00+00:00",
                "2026-08-16T00:00:01+00:00",
                newer_job.job_id,
            ),
        )

    claimed = store.claim_next_job("2026-08-16T00:00:00Z")

    assert claimed is not None
    assert claimed.job_id == older_job.job_id
    assert claimed.status == "processing"
    assert store.get_job(older_job.job_id).status == "processing"
    second_claim = store.claim_next_job("2026-08-16T00:00:00Z")
    assert second_claim is not None
    assert second_claim.job_id == newer_job.job_id
    assert store.claim_next_job("2026-08-16T00:00:00Z") is None
    assert store.get_job(future_job.job_id).status == "pending"


def test_claim_next_job_does_not_claim_later_same_day_job(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    _make_job_available(store, job.job_id)

    with store._connect() as connection:
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?
            WHERE job_id = ?
            """,
            ("2026-08-16T23:59:00+00:00", job.job_id),
        )

    assert store.claim_next_job("2026-08-16T00:00:00+00:00") is None
    assert store.get_job(job.job_id).status == "pending"


@pytest.mark.parametrize(
    "claim_time",
    ["2026-08-16T00:00:00Z", "2026-08-16T00:00:00+00:00"],
)
def test_claim_next_job_claims_legacy_z_available_at_at_exact_time(
    tmp_path: Path,
    claim_time: str,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    _make_job_available(store, job.job_id)

    with store._connect() as connection:
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = ?, created_at = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (
                "2026-08-16T00:00:00Z",
                "2026-08-15T23:59:59Z",
                "2026-08-15T23:59:59Z",
                job.job_id,
            ),
        )

    claimed = store.claim_next_job(claim_time)

    assert claimed is not None
    assert claimed.job_id == job.job_id
    assert claimed.available_at == "2026-08-16T00:00:00+00:00"
    assert claimed.created_at == "2026-08-15T23:59:59+00:00"
    assert store.get_job(job.job_id).status == "processing"


def test_claim_next_job_sets_claimed_at_and_skips_active_processing_job(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    _make_job_available(store, job.job_id)

    claimed = store.claim_next_job(
        "2026-08-16T00:00:00+00:00", lease_seconds=60
    )

    assert claimed is not None
    assert claimed.job_id == job.job_id
    assert claimed.status == "processing"
    assert claimed.claimed_at == "2026-08-16T00:00:00+00:00"
    assert store.claim_next_job(
        "2026-08-16T00:00:30+00:00", lease_seconds=60
    ) is None
    assert store.get_job(job.job_id).claimed_at == "2026-08-16T00:00:00+00:00"


def test_claim_next_job_recovers_expired_processing_job_after_lease(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    _make_job_available(store, job.job_id)
    assert store.claim_next_job(
        "2026-08-16T00:00:00+00:00", lease_seconds=60
    ) is not None

    early = store.claim_next_job("2026-08-16T00:00:59+00:00", lease_seconds=60)
    recovered = store.claim_next_job(
        "2026-08-16T00:01:00+00:00", lease_seconds=60
    )

    assert early is None
    assert recovered is not None
    assert recovered.job_id == job.job_id
    assert recovered.status == "processing"
    assert recovered.claimed_at == "2026-08-16T00:01:00+00:00"
    assert store.get_job(job.job_id).attempt_count == 0


def test_stale_worker_cannot_complete_reclaimed_job(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    _make_job_available(store, job.job_id)
    first = store.claim_next_job("2026-08-16T00:00:00+00:00", lease_seconds=60)
    second = store.claim_next_job("2026-08-16T00:01:00+00:00", lease_seconds=60)

    assert first is not None
    assert second is not None
    assert second.job_id == job.job_id
    assert store.complete_job(job.job_id, claimed_at=first.claimed_at) is False
    assert store.get_job(job.job_id).status == "processing"
    assert store.complete_job(job.job_id, claimed_at=second.claimed_at) is True
    assert store.get_job(job.job_id).status == "completed"


def test_complete_job_marks_processing_job_completed(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    claimed = store.claim_next_job("2099-01-01T00:00:00+00:00")

    assert claimed is not None
    assert store.complete_job(job.job_id) is True

    completed = store.get_job(job.job_id)
    assert completed.status == "completed"
    assert completed.last_error is None


def test_pending_job_cannot_be_completed(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)

    assert store.complete_job(job.job_id) is False
    assert store.get_job(job.job_id).status == "pending"


def test_completed_job_cannot_be_retried_by_stale_worker(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = _record_sample_observation(store)
    assert store.claim_next_job("2099-01-01T00:00:00+00:00") is not None
    assert store.complete_job(job.job_id) is True

    assert (
        store.retry_job(
            job.job_id,
            "stale worker error",
            "2026-08-16T00:00:00+00:00",
        )
        is False
    )
    completed = store.get_job(job.job_id)
    assert completed.status == "completed"
    assert completed.attempt_count == 0
    assert completed.last_error is None


def test_retry_job_becomes_failed_after_third_attempt_and_keeps_evidence(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, job = _record_sample_observation(store)

    for attempt in range(3):
        assert store.claim_next_job("2099-01-01T00:00:00+00:00") is not None
        assert store.retry_job(
            job.job_id,
            f"vector down {attempt}",
            "2026-08-16T00:00:00+00:00",
            max_attempts=3,
        ) is True

    failed = store.get_job(job.job_id)
    assert failed.status == "failed"
    assert failed.attempt_count == 3
    assert failed.available_at == "2026-08-16T00:00:00+00:00"
    assert failed.last_error == "vector down 2"
    assert (
        store.get_observation("world-a", "SV001", observation.observation_id)
        == observation
    )

    with sqlite3.connect(store.sqlite_path) as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM world_events WHERE event_id = ?",
                (event.event_id,),
            ).fetchone()[0]
            == 1
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM npc_observations WHERE observation_id = ?",
                (observation.observation_id,),
            ).fetchone()[0]
            == 1
        )


def _candidate(
    content: str,
    *,
    dedupe_key: str = "episodic:bridge-closed",
    source_actor_id: str = "player-a",
) -> AtomCandidate:
    return AtomCandidate(
        memory_type="episodic",
        content=content,
        epistemic_status="heard",
        source_actor_id=source_actor_id,
        confidence=0.8,
        importance=0.4,
        emotional_valence=0.1,
        emotion={"curiosity": 0.2},
        dedupe_key=dedupe_key,
    )


def test_atom_candidate_generates_stable_non_empty_unicode_dedupe_key():
    first = AtomCandidate(
        memory_type="episodic",
        content="阿岚说东桥今晚关闭。",
        epistemic_status="heard",
        confidence=0.8,
        importance=0.4,
        emotional_valence=0.1,
    )
    second = AtomCandidate(
        memory_type="episodic",
        content="阿岚说东桥今晚关闭。",
        epistemic_status="heard",
        confidence=0.8,
        importance=0.4,
        emotional_valence=0.1,
    )
    other = AtomCandidate(
        memory_type="episodic",
        content="阿岚说西桥今晚关闭。",
        epistemic_status="heard",
        confidence=0.8,
        importance=0.4,
        emotional_valence=0.1,
    )

    assert first.dedupe_key
    assert first.dedupe_key == second.dedupe_key
    assert first.dedupe_key != other.dedupe_key


def test_upsert_atom_inserts_candidate_with_source_evidence(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, _ = _record_sample_observation(store)

    atom = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira said the east bridge closed."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )

    assert atom.world_id == "world-a"
    assert atom.npc_id == "SV001"
    assert atom.content == "Mira said the east bridge closed."
    assert atom.lifecycle_status == "active"
    assert atom.version == 1
    assert atom.source_event_id == event.event_id
    assert atom.source_observation_id == observation.observation_id
    assert atom.source_actor_id == "player-a"


def test_upsert_atom_skips_identical_active_dedupe_key(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, _ = _record_sample_observation(store)

    first = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira said the east bridge closed."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )
    second = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira said the east bridge closed."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )

    assert second.memory_id == first.memory_id
    assert second.version == 1

    with store._connect() as connection:
        count = connection.execute("SELECT COUNT(*) FROM memory_atoms").fetchone()[0]

    assert count == 1


def test_upsert_atom_merges_active_same_world_npc_dedupe_and_updates_source(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, _ = _record_sample_observation(store)
    new_event, new_observation, _ = store.record_observation(
        world_id="world-a",
        npc_id="SV001",
        event_type="dialogue_turn",
        acquisition_mode="heard",
        source_actor_id="player-b",
        perceived_content="Player B repeated the bridge closure.",
    )

    first = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira said the east bridge closed."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )
    second = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate(
            "Mira said the east bridge closed after the power surge.",
            source_actor_id="player-b",
        ),
        source_event_id=new_event.event_id,
        source_observation_id=new_observation.observation_id,
    )

    assert second.memory_id == first.memory_id
    assert second.version == 2
    assert second.content == "Mira said the east bridge closed after the power surge."
    assert second.source_event_id == new_event.event_id
    assert second.source_observation_id == new_observation.observation_id
    assert second.source_actor_id == "player-b"


def test_upsert_atom_concurrent_same_key_is_idempotent(tmp_path: Path):
    sqlite_path = tmp_path / "town.db"
    store = MemoryStore(sqlite_path, short_limit=10)
    event, observation, _ = _record_sample_observation(store)
    candidate = _candidate("Mira said the east bridge closed.")

    def upsert_once() -> str:
        thread_store = MemoryStore(sqlite_path, short_limit=10)
        atom = thread_store.upsert_atom(
            world_id="world-a",
            npc_id="SV001",
            candidate=candidate,
            source_event_id=event.event_id,
            source_observation_id=observation.observation_id,
        )
        return atom.memory_id

    with ThreadPoolExecutor(max_workers=8) as executor:
        memory_ids = list(executor.map(lambda _: upsert_once(), range(16)))

    assert len(set(memory_ids)) == 1
    with store._connect() as connection:
        count = connection.execute("SELECT COUNT(*) FROM memory_atoms").fetchone()[0]

    assert count == 1


def test_upsert_atom_does_not_merge_across_npcs_or_superseded_atoms(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, _ = _record_sample_observation(store)
    first = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira said the east bridge closed."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )

    other_npc = store.upsert_atom(
        world_id="world-a",
        npc_id="SV002",
        candidate=_candidate("Mira said the east bridge closed for SV002."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )
    with store._connect() as connection:
        connection.execute(
            """
            UPDATE memory_atoms
            SET lifecycle_status = 'superseded'
            WHERE memory_id = ?
            """,
            (first.memory_id,),
        )

    replacement = store.upsert_atom(
        world_id="world-a",
        npc_id="SV001",
        candidate=_candidate("Mira repeated the east bridge closure."),
        source_event_id=event.event_id,
        source_observation_id=observation.observation_id,
    )

    assert other_npc.memory_id != first.memory_id
    assert replacement.memory_id != first.memory_id
    assert replacement.version == 1
