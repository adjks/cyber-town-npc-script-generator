from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from backend.memory.models import SceneBlackboard
from backend.memory.schema import SCHEMA_SQL


class MemoryStore:
    def __init__(self, sqlite_path: Path, short_limit: int):
        self.sqlite_path = Path(sqlite_path)
        self.short_limit = short_limit
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA_SQL)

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
