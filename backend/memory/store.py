from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from backend.memory.models import SceneBlackboard
from backend.memory.phase2_models import (
    AtomCandidate,
    MemoryAtom,
    MemoryProcessingJob,
    NPCObservation,
    PerspectiveScene,
    WorldEvent,
)
from backend.memory.schema import SCHEMA_SQL


class MemoryStore:
    def __init__(self, sqlite_path: Path, short_limit: int):
        self.sqlite_path = Path(sqlite_path)
        self.short_limit = short_limit
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA_SQL)
            self._migrate_schema(connection)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.sqlite_path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def append_dialogue(
        self,
        player_id: str,
        npc_id: str,
        speaker: str,
        text: str,
        emotion: str,
        slot: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO dialogue_events
                    (player_id, npc_id, speaker, text, emotion, slot)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (player_id, npc_id, speaker, text, emotion, slot),
            )

    def get_short_memory(self, player_id: str, npc_id: str) -> list[sqlite3.Row]:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                SELECT *
                FROM (
                    SELECT *
                    FROM dialogue_events
                    WHERE player_id = ? AND npc_id = ?
                    ORDER BY event_id DESC
                    LIMIT ?
                )
                ORDER BY event_id ASC
                """,
                (player_id, npc_id, self.short_limit),
            )
            return list(cursor.fetchall())

    def add_long_memory(
        self, player_id: str, npc_id: str, text: str, emotion: str
    ) -> str:
        memory_id = str(uuid4())
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO long_term_memories
                    (memory_id, player_id, npc_id, text, emotion)
                VALUES (?, ?, ?, ?, ?)
                """,
                (memory_id, player_id, npc_id, text, emotion),
            )
        return memory_id

    def list_long_memories(
        self, player_id: str, npc_id: str, limit: int = 20
    ) -> list[sqlite3.Row]:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                SELECT *
                FROM long_term_memories
                WHERE player_id = ? AND npc_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (player_id, npc_id, limit),
            )
            return list(cursor.fetchall())

    def get_relationship(self, player_id: str, npc_id: str) -> dict[str, object]:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                SELECT player_id, npc_id, score, level, last_delta, reason, updated_at
                FROM relationships
                WHERE player_id = ? AND npc_id = ?
                """,
                (player_id, npc_id),
            )
            row = cursor.fetchone()

        if row is None:
            return {
                "player_id": player_id,
                "npc_id": npc_id,
                "score": 0,
                "level": "stranger",
                "last_delta": 0,
                "reason": "initial state",
                "updated_at": None,
            }
        return dict(row)

    def save_relationship(
        self,
        player_id: str,
        npc_id: str,
        score: int,
        level: str,
        last_delta: int,
        reason: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO relationships
                    (player_id, npc_id, score, level, last_delta, reason, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(player_id, npc_id) DO UPDATE SET
                    score = excluded.score,
                    level = excluded.level,
                    last_delta = excluded.last_delta,
                    reason = excluded.reason,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (player_id, npc_id, score, level, last_delta, reason),
            )

    def save_scene_blackboard(
        self, world_id: str, npc_id: str, board: SceneBlackboard
    ) -> None:
        normalized_board = SceneBlackboard.model_validate(board.model_dump())
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO scene_blackboards
                    (world_id, npc_id, state_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(world_id, npc_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (world_id, npc_id, normalized_board.model_dump_json()),
            )

    def get_scene_blackboard(
        self, world_id: str, npc_id: str
    ) -> SceneBlackboard | None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                SELECT state_json
                FROM scene_blackboards
                WHERE world_id = ? AND npc_id = ?
                """,
                (world_id, npc_id),
            )
            row = cursor.fetchone()

        if row is None:
            return None
        return SceneBlackboard.model_validate_json(row["state_json"])

    def record_observation(
        self,
        *,
        world_id: str,
        npc_id: str,
        event_type: str,
        content: dict[str, object] | None = None,
        occurred_at: str | None = None,
        location_id: str | None = None,
        participants: list[str] | None = None,
        observers: list[str] | None = None,
        acquisition_mode: str,
        perceived_content: str,
        confidence: float = 1.0,
        emotion: dict[str, object] | None = None,
        source_actor_id: str | None = None,
        source_turn_id: str | None = None,
        raw_message_ids: list[str] | None = None,
    ) -> tuple[WorldEvent, NPCObservation, MemoryProcessingJob]:
        event_id = str(uuid4())
        observation_id = str(uuid4())
        job_id = str(uuid4())
        created_at = self._utc_now()
        event_time = self._normalize_utc_timestamp(occurred_at or created_at)

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO world_events
                    (
                        event_id, world_id, event_type, content_json, occurred_at,
                        location_id, participants_json, source_turn_id,
                        observers_json, raw_message_ids_json, created_at
                    )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    world_id,
                    event_type,
                    self._dump_json(content or {}),
                    event_time,
                    location_id,
                    self._dump_json(participants or []),
                    source_turn_id,
                    self._dump_json(observers if observers is not None else [npc_id]),
                    self._dump_json(raw_message_ids or []),
                    created_at,
                ),
            )
            connection.execute(
                """
                INSERT INTO npc_observations
                    (
                        observation_id, event_id, world_id, observer_npc_id,
                        acquisition_mode, source_actor_id, perceived_content,
                        confidence, emotion_json, created_at
                    )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    observation_id,
                    event_id,
                    world_id,
                    npc_id,
                    acquisition_mode,
                    source_actor_id,
                    perceived_content,
                    confidence,
                    self._dump_json(emotion or {}),
                    created_at,
                ),
            )
            connection.execute(
                """
                INSERT INTO memory_processing_jobs
                    (
                        job_id, world_id, observation_id, available_at,
                        created_at, updated_at
                    )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, world_id, observation_id, created_at, created_at, created_at),
            )
            event_row = connection.execute(
                "SELECT * FROM world_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            observation_row = connection.execute(
                "SELECT * FROM npc_observations WHERE observation_id = ?",
                (observation_id,),
            ).fetchone()
            job_row = connection.execute(
                "SELECT * FROM memory_processing_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()

        return (
            self._row_to_world_event(event_row),
            self._row_to_observation(observation_row),
            self._row_to_job(job_row),
        )

    def get_observation(
        self, world_id: str, npc_id: str, observation_id: str
    ) -> NPCObservation | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM npc_observations
                WHERE world_id = ?
                  AND observer_npc_id = ?
                  AND observation_id = ?
                """,
                (world_id, npc_id, observation_id),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_observation(row)

    def get_observation_for_job(
        self, world_id: str, observation_id: str
    ) -> NPCObservation | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM npc_observations
                WHERE world_id = ?
                  AND observation_id = ?
                """,
                (world_id, observation_id),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_observation(row)

    def get_world_event(self, world_id: str, event_id: str) -> WorldEvent | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM world_events
                WHERE world_id = ?
                  AND event_id = ?
                """,
                (world_id, event_id),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_world_event(row)

    def list_observations_for_event(self, world_id: str, event_id: str) -> list[NPCObservation]:
        """Return only persisted direct observations for a world event."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM npc_observations
                WHERE world_id = ? AND event_id = ?
                ORDER BY observer_npc_id, observation_id
                """,
                (world_id, event_id),
            ).fetchall()
        return [self._row_to_observation(row) for row in rows]

    def get_job(self, job_id: str) -> MemoryProcessingJob | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM memory_processing_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_job(row)

    def claim_next_job(
        self, now: str, *, lease_seconds: int = 300
    ) -> MemoryProcessingJob | None:
        claim_time = self._normalize_utc_timestamp(now)
        lease_expired_before = (
            datetime.fromisoformat(claim_time) - timedelta(seconds=lease_seconds)
        ).isoformat()
        updated_at = self._utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._normalize_legacy_job_timestamps(connection)
            connection.execute(
                """
                UPDATE memory_processing_jobs
                SET status = 'retryable',
                    available_at = ?,
                    updated_at = ?
                WHERE status = 'processing'
                  AND COALESCE(claimed_at, updated_at) <= ?
                """,
                (claim_time, updated_at, lease_expired_before),
            )
            row = connection.execute(
                """
                SELECT job_id
                FROM memory_processing_jobs
                WHERE status IN ('pending', 'retryable')
                  AND available_at <= ?
                ORDER BY available_at ASC, created_at ASC
                LIMIT 1
                """,
                (claim_time,),
            ).fetchone()
            if row is None:
                return None
            claimed = connection.execute(
                """
                UPDATE memory_processing_jobs
                SET status = 'processing',
                    claimed_at = ?,
                    last_error = NULL,
                    updated_at = ?
                WHERE job_id = ?
                  AND status IN ('pending', 'retryable')
                RETURNING *
                """,
                (claim_time, updated_at, row["job_id"]),
            ).fetchone()

        if claimed is None:
            return None
        return self._row_to_job(claimed)

    def complete_job(self, job_id: str, *, claimed_at: str | None = None) -> bool:
        updated_at = self._utc_now()
        normalized_claim = (
            self._normalize_utc_timestamp(claimed_at) if claimed_at is not None else None
        )
        lease_clause = "AND claimed_at = ?" if normalized_claim is not None else ""
        params = (
            [updated_at, job_id, normalized_claim]
            if normalized_claim is not None
            else [updated_at, job_id]
        )
        with self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE memory_processing_jobs
                SET status = 'completed',
                    last_error = NULL,
                    updated_at = ?
                WHERE job_id = ?
                  AND status = 'processing'
                  {lease_clause}
                """,
                params,
            )
            return cursor.rowcount == 1

    def retry_job(
        self,
        job_id: str,
        error: str,
        available_at: str,
        *,
        max_attempts: int = 3,
        claimed_at: str | None = None,
    ) -> bool:
        retry_at = self._normalize_utc_timestamp(available_at)
        updated_at = self._utc_now()
        normalized_claim = (
            self._normalize_utc_timestamp(claimed_at) if claimed_at is not None else None
        )
        lease_clause = "AND claimed_at = ?" if normalized_claim is not None else ""
        params: list[object] = [max_attempts, error, retry_at, updated_at, job_id]
        if normalized_claim is not None:
            params.append(normalized_claim)
        with self._connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE memory_processing_jobs
                SET attempt_count = attempt_count + 1,
                    status = CASE
                        WHEN attempt_count + 1 >= ? THEN 'failed'
                        ELSE 'retryable'
                    END,
                    last_error = ?,
                    available_at = ?,
                    claimed_at = NULL,
                    updated_at = ?
                WHERE job_id = ?
                  AND status = 'processing'
                  {lease_clause}
                """,
                params,
            )
            return cursor.rowcount == 1

    def upsert_atom(
        self,
        *,
        world_id: str,
        npc_id: str,
        candidate: AtomCandidate,
        source_event_id: str | None = None,
        source_observation_id: str | None = None,
    ) -> MemoryAtom:
        now = self._utc_now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT *
                FROM memory_atoms
                WHERE world_id = ?
                  AND npc_id = ?
                  AND dedupe_key = ?
                  AND lifecycle_status = 'active'
                """,
                (world_id, npc_id, candidate.dedupe_key),
            ).fetchone()

            if existing is not None:
                if self._atom_matches_candidate(existing, candidate):
                    return self._row_to_atom(existing)
                row = connection.execute(
                    """
                    UPDATE memory_atoms
                    SET memory_type = ?,
                        content = ?,
                        subject_id = ?,
                        predicate = ?,
                        object_id = ?,
                        epistemic_status = ?,
                        confidence = ?,
                        importance = ?,
                        emotional_valence = ?,
                        emotion_json = ?,
                        visibility_scope = ?,
                        source_event_id = ?,
                        source_observation_id = ?,
                        source_actor_id = ?,
                        version = version + 1,
                        updated_at = ?
                    WHERE memory_id = ?
                    RETURNING *
                    """,
                    (
                        candidate.memory_type,
                        candidate.content,
                        candidate.subject_id,
                        candidate.predicate,
                        candidate.object_id,
                        candidate.epistemic_status,
                        candidate.confidence,
                        candidate.importance,
                        candidate.emotional_valence,
                        self._dump_json(candidate.emotion),
                        candidate.visibility_scope,
                        source_event_id,
                        source_observation_id,
                        candidate.source_actor_id,
                        now,
                        existing["memory_id"],
                    ),
                ).fetchone()
                return self._row_to_atom(row)

            memory_id = str(uuid4())
            row = connection.execute(
                """
                INSERT INTO memory_atoms
                    (
                        memory_id, world_id, npc_id, memory_type, content,
                        subject_id, predicate, object_id, epistemic_status,
                        source_event_id, source_observation_id, source_actor_id,
                        confidence, importance, emotional_valence, emotion_json,
                        visibility_scope, lifecycle_status, version, dedupe_key,
                        valid_from, created_at, updated_at
                    )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                RETURNING *
                """,
                (
                    memory_id,
                    world_id,
                    npc_id,
                    candidate.memory_type,
                    candidate.content,
                    candidate.subject_id,
                    candidate.predicate,
                    candidate.object_id,
                    candidate.epistemic_status,
                    source_event_id,
                    source_observation_id,
                    candidate.source_actor_id,
                    candidate.confidence,
                    candidate.importance,
                    candidate.emotional_valence,
                    self._dump_json(candidate.emotion),
                    candidate.visibility_scope,
                    "active",
                    1,
                    candidate.dedupe_key,
                    now,
                    now,
                    now,
                ),
            ).fetchone()
        return self._row_to_atom(row)

    def list_active_atoms(self, world_id: str, npc_id: str) -> list[MemoryAtom]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM memory_atoms
                WHERE world_id = ?
                  AND npc_id = ?
                  AND lifecycle_status = 'active'
                ORDER BY created_at ASC, memory_id ASC
                """,
                (world_id, npc_id),
            ).fetchall()

        return [self._row_to_atom(row) for row in rows]

    def get_open_scene(self, world_id: str, npc_id: str) -> PerspectiveScene | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT *
                FROM perspective_scenes
                WHERE world_id = ?
                  AND npc_id = ?
                  AND status = 'open'
                ORDER BY started_at DESC, created_at DESC
                LIMIT 1
                """,
                (world_id, npc_id),
            ).fetchone()

        if row is None:
            return None
        return self._row_to_scene(row)

    def list_closed_scenes(self, world_id: str, npc_id: str) -> list[PerspectiveScene]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM perspective_scenes
                WHERE world_id = ?
                  AND npc_id = ?
                  AND status = 'closed'
                ORDER BY ended_at ASC, created_at ASC
                """,
                (world_id, npc_id),
            ).fetchall()

        return [self._row_to_scene(row) for row in rows]

    def list_unindexed_closed_scenes(
        self, world_id: str | None = None, npc_id: str | None = None
    ) -> list[PerspectiveScene]:
        where_clauses = ["status = 'closed'", "vector_indexed_at IS NULL"]
        params: list[str] = []
        if world_id is not None:
            where_clauses.append("world_id = ?")
            params.append(world_id)
        if npc_id is not None:
            where_clauses.append("npc_id = ?")
            params.append(npc_id)

        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT *
                FROM perspective_scenes
                WHERE {" AND ".join(where_clauses)}
                ORDER BY ended_at ASC, created_at ASC
                """,
                params,
            ).fetchall()

        return [self._row_to_scene(row) for row in rows]

    def mark_scene_indexed(self, scene_id: str, indexed_at: str) -> bool:
        timestamp = self._normalize_utc_timestamp(indexed_at)
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE perspective_scenes
                SET vector_indexed_at = ?,
                    updated_at = ?
                WHERE scene_id = ?
                  AND status = 'closed'
                """,
                (timestamp, timestamp, scene_id),
            )
            return cursor.rowcount == 1

    def append_atoms_to_open_scene(
        self,
        *,
        world_id: str,
        npc_id: str,
        location_id: str | None,
        atoms: list[MemoryAtom],
        now: str,
        max_atoms: int = 10,
        idle_minutes: int = 30,
    ) -> tuple[PerspectiveScene | None, list[PerspectiveScene]]:
        if not atoms:
            return self.get_open_scene(world_id, npc_id), []

        timestamp = self._normalize_utc_timestamp(now)
        closed_scenes: list[PerspectiveScene] = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            open_row = connection.execute(
                """
                SELECT *
                FROM perspective_scenes
                WHERE world_id = ?
                  AND npc_id = ?
                  AND status = 'open'
                ORDER BY started_at DESC, created_at DESC
                LIMIT 1
                """,
                (world_id, npc_id),
            ).fetchone()

            if open_row is not None and self._scene_should_close(
                open_row,
                location_id=location_id,
                now=timestamp,
                max_atoms=max_atoms,
                idle_minutes=idle_minutes,
            ):
                closed_row = self._close_scene_row(connection, open_row["scene_id"], timestamp)
                closed_scenes.append(self._row_to_scene(closed_row))
                open_row = None

            existing_scene_atom_ids = self._scene_atom_ids(connection, world_id, npc_id)
            new_atoms = [
                atom for atom in atoms if atom.memory_id not in existing_scene_atom_ids
            ]
            if not new_atoms:
                return (
                    self._row_to_scene(open_row) if open_row is not None else None,
                    closed_scenes,
                )

            atom_ids = [atom.memory_id for atom in new_atoms]
            atom_texts = [atom.content for atom in new_atoms]
            if open_row is None:
                scene_id = str(uuid4())
                row = connection.execute(
                    """
                    INSERT INTO perspective_scenes
                        (
                            scene_id, world_id, npc_id, location_id, started_at,
                            summary, evidence_memory_ids_json, status,
                            created_at, updated_at
                        )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                    RETURNING *
                    """,
                    (
                        scene_id,
                        world_id,
                        npc_id,
                        location_id,
                        timestamp,
                        self._summarize_scene(atom_texts),
                        self._dump_json(atom_ids),
                        timestamp,
                        timestamp,
                    ),
                ).fetchone()
                return self._row_to_scene(row), closed_scenes

            evidence_ids = self._load_json(open_row["evidence_memory_ids_json"])
            merged_ids = list(dict.fromkeys([*evidence_ids, *atom_ids]))
            summary = self._summarize_scene(
                self._scene_summary_parts(open_row["summary"], atom_texts)
            )
            row = connection.execute(
                """
                UPDATE perspective_scenes
                SET location_id = ?,
                    summary = ?,
                    evidence_memory_ids_json = ?,
                    updated_at = ?
                WHERE scene_id = ?
                RETURNING *
                """,
                (
                    open_row["location_id"] if open_row["location_id"] else location_id,
                    summary,
                    self._dump_json(merged_ids),
                    timestamp,
                    open_row["scene_id"],
                ),
            ).fetchone()
            if len(merged_ids) >= max_atoms:
                row = self._close_scene_row(connection, row["scene_id"], timestamp)
                closed_scenes.append(self._row_to_scene(row))
                return None, closed_scenes
        return self._row_to_scene(row), closed_scenes

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(UTC).replace(microsecond=0).isoformat()

    @classmethod
    def _normalize_utc_timestamp(cls, value: str) -> str:
        normalized = value
        if normalized.endswith("Z"):
            normalized = f"{normalized[:-1]}+00:00"
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).replace(microsecond=0).isoformat()

    @staticmethod
    def _normalize_legacy_job_timestamps(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            UPDATE memory_processing_jobs
            SET available_at = CASE
                    WHEN available_at LIKE '%Z'
                    THEN substr(available_at, 1, length(available_at) - 1)
                        || '+00:00'
                    ELSE available_at
                END,
                created_at = CASE
                    WHEN created_at LIKE '%Z'
                    THEN substr(created_at, 1, length(created_at) - 1)
                        || '+00:00'
                    ELSE created_at
                END,
                updated_at = CASE
                    WHEN updated_at LIKE '%Z'
                    THEN substr(updated_at, 1, length(updated_at) - 1)
                        || '+00:00'
                    ELSE updated_at
                END,
                claimed_at = CASE
                    WHEN claimed_at LIKE '%Z'
                    THEN substr(claimed_at, 1, length(claimed_at) - 1)
                        || '+00:00'
                    ELSE claimed_at
                END
            WHERE available_at LIKE '%Z'
               OR created_at LIKE '%Z'
               OR updated_at LIKE '%Z'
               OR claimed_at LIKE '%Z'
            """
        )

    @staticmethod
    def _migrate_schema(connection: sqlite3.Connection) -> None:
        scene_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(perspective_scenes)")
        }
        if "vector_indexed_at" not in scene_columns:
            connection.execute(
                "ALTER TABLE perspective_scenes ADD COLUMN vector_indexed_at TEXT"
            )
        job_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(memory_processing_jobs)")
        }
        if "claimed_at" not in job_columns:
            connection.execute(
                "ALTER TABLE memory_processing_jobs ADD COLUMN claimed_at TEXT"
            )
        event_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(world_events)")
        }
        if "observers_json" not in event_columns:
            connection.execute(
                "ALTER TABLE world_events ADD COLUMN observers_json TEXT NOT NULL DEFAULT '[]'"
            )

    @staticmethod
    def _dump_json(value: object) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _load_json(value: str) -> object:
        return json.loads(value)

    def _row_to_world_event(self, row: sqlite3.Row) -> WorldEvent:
        return WorldEvent(
            event_id=row["event_id"],
            world_id=row["world_id"],
            event_type=row["event_type"],
            content=self._load_json(row["content_json"]),
            occurred_at=row["occurred_at"],
            location_id=row["location_id"],
            participants=self._load_json(row["participants_json"]),
            observers=self._load_json(row["observers_json"]) if "observers_json" in row.keys() else [],
            truth_status=row["truth_status"],
            source_turn_id=row["source_turn_id"],
            raw_message_ids=self._load_json(row["raw_message_ids_json"]),
            created_at=row["created_at"],
        )

    def _row_to_observation(self, row: sqlite3.Row) -> NPCObservation:
        return NPCObservation(
            observation_id=row["observation_id"],
            event_id=row["event_id"],
            world_id=row["world_id"],
            observer_npc_id=row["observer_npc_id"],
            acquisition_mode=row["acquisition_mode"],
            source_actor_id=row["source_actor_id"],
            perceived_content=row["perceived_content"],
            confidence=row["confidence"],
            emotion=self._load_json(row["emotion_json"]),
            created_at=row["created_at"],
        )

    def _row_to_atom(self, row: sqlite3.Row) -> MemoryAtom:
        return MemoryAtom(
            memory_id=row["memory_id"],
            world_id=row["world_id"],
            npc_id=row["npc_id"],
            memory_type=row["memory_type"],
            content=row["content"],
            subject_id=row["subject_id"],
            predicate=row["predicate"],
            object_id=row["object_id"],
            epistemic_status=row["epistemic_status"],
            source_event_id=row["source_event_id"],
            source_observation_id=row["source_observation_id"],
            source_actor_id=row["source_actor_id"],
            confidence=row["confidence"],
            importance=row["importance"],
            emotional_valence=row["emotional_valence"],
            emotion=self._load_json(row["emotion_json"]),
            visibility_scope=row["visibility_scope"],
            lifecycle_status=row["lifecycle_status"],
            version=row["version"],
            dedupe_key=row["dedupe_key"],
            valid_from=row["valid_from"],
            valid_to=row["valid_to"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_scene(self, row: sqlite3.Row) -> PerspectiveScene:
        return PerspectiveScene(
            scene_id=row["scene_id"],
            world_id=row["world_id"],
            npc_id=row["npc_id"],
            location_id=row["location_id"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            summary=row["summary"],
            unresolved_threads=self._load_json(row["unresolved_threads_json"]),
            evidence_memory_ids=self._load_json(row["evidence_memory_ids_json"]),
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> MemoryProcessingJob:
        return MemoryProcessingJob(
            job_id=row["job_id"],
            world_id=row["world_id"],
            observation_id=row["observation_id"],
            status=row["status"],
            attempt_count=row["attempt_count"],
            available_at=row["available_at"],
            claimed_at=row["claimed_at"],
            last_error=row["last_error"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _atom_matches_candidate(row: sqlite3.Row, candidate: AtomCandidate) -> bool:
        return (
            row["memory_type"] == candidate.memory_type
            and row["content"] == candidate.content
            and row["subject_id"] == candidate.subject_id
            and row["predicate"] == candidate.predicate
            and row["object_id"] == candidate.object_id
            and row["epistemic_status"] == candidate.epistemic_status
            and row["confidence"] == candidate.confidence
            and row["importance"] == candidate.importance
            and row["emotional_valence"] == candidate.emotional_valence
            and json.loads(row["emotion_json"]) == candidate.emotion
            and row["visibility_scope"] == candidate.visibility_scope
        )

    @classmethod
    def _scene_should_close(
        cls,
        row: sqlite3.Row,
        *,
        location_id: str | None,
        now: str,
        max_atoms: int,
        idle_minutes: int,
    ) -> bool:
        evidence_ids = cls._load_json(row["evidence_memory_ids_json"])
        if len(evidence_ids) >= max_atoms:
            return True
        if row["location_id"] != location_id:
            return True
        updated_at = datetime.fromisoformat(row["updated_at"])
        current_time = datetime.fromisoformat(now)
        return (current_time - updated_at).total_seconds() >= idle_minutes * 60

    @classmethod
    def _scene_atom_ids(
        cls,
        connection: sqlite3.Connection,
        world_id: str,
        npc_id: str,
    ) -> set[str]:
        rows = connection.execute(
            """
            SELECT evidence_memory_ids_json
            FROM perspective_scenes
            WHERE world_id = ?
              AND npc_id = ?
            """,
            (world_id, npc_id),
        ).fetchall()
        memory_ids: set[str] = set()
        for row in rows:
            memory_ids.update(cls._load_json(row["evidence_memory_ids_json"]))
        return memory_ids

    @classmethod
    def _close_scene_row(
        cls,
        connection: sqlite3.Connection,
        scene_id: str,
        ended_at: str,
    ) -> sqlite3.Row:
        return connection.execute(
            """
            UPDATE perspective_scenes
            SET status = 'closed',
                ended_at = ?,
                updated_at = ?
            WHERE scene_id = ?
            RETURNING *
            """,
            (ended_at, ended_at, scene_id),
        ).fetchone()

    @staticmethod
    def _summarize_scene(parts: list[str]) -> str:
        summary = " ".join(part.strip() for part in parts if part.strip())
        return summary[:500] if summary else "No salient memory."

    @staticmethod
    def _scene_summary_parts(existing_summary: str, atom_texts: list[str]) -> list[str]:
        return [existing_summary, *atom_texts]
