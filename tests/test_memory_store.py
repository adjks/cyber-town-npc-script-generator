from pathlib import Path
import json
import sqlite3
import sys

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.memory.store import MemoryStore
from backend.memory.models import SceneBlackboard


def test_short_memory_is_scoped_by_player_and_npc(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=2)

    store.append_dialogue("P1", "SV001", "player", "hello", "neutral", "small_talk")
    store.append_dialogue("P2", "SV001", "player", "other", "neutral", "small_talk")
    store.append_dialogue("P1", "SV001", "npc", "hi", "friendly", "small_talk")

    records = store.get_short_memory("P1", "SV001")

    assert [record["text"] for record in records] == ["hello", "hi"]


def test_long_memory_round_trip(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)

    memory_id = store.add_long_memory("P1", "SV001", "Player likes music.", "friendly")
    records = store.list_long_memories("P1", "SV001")

    assert records[0]["memory_id"] == memory_id
    assert records[0]["text"] == "Player likes music."


def test_long_memories_are_listed_newest_first_for_rapid_inserts(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)

    first_id = store.add_long_memory("P1", "SV001", "First memory.", "neutral")
    second_id = store.add_long_memory("P1", "SV001", "Second memory.", "friendly")
    third_id = store.add_long_memory("P1", "SV001", "Third memory.", "happy")

    records = store.list_long_memories("P1", "SV001")

    assert [record["memory_id"] for record in records] == [
        third_id,
        second_id,
        first_id,
    ]


def test_scene_blackboard_is_scoped_and_bounded(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    board = SceneBlackboard(
        current_topic="rumor",
        emotions={"anger": 0.7},
        recent_actions=[str(index) for index in range(7)],
        unresolved_questions=[str(index) for index in range(5)],
    )

    store.save_scene_blackboard("world-a", "SV001", board)

    loaded = store.get_scene_blackboard("world-a", "SV001")

    assert loaded is not None
    assert loaded.current_topic == "rumor"
    assert loaded.recent_actions == ["2", "3", "4", "5", "6"]
    assert loaded.unresolved_questions == ["2", "3", "4"]
    assert store.get_scene_blackboard("world-b", "SV001") is None


def test_scene_blackboard_save_bounds_mutated_lists(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    board = SceneBlackboard()
    board.recent_actions.extend(str(index) for index in range(7))
    board.unresolved_questions.extend(str(index) for index in range(5))

    store.save_scene_blackboard("world-a", "SV001", board)

    loaded = store.get_scene_blackboard("world-a", "SV001")

    assert loaded is not None
    assert loaded.recent_actions == ["2", "3", "4", "5", "6"]
    assert loaded.unresolved_questions == ["2", "3", "4"]
    with sqlite3.connect(store.sqlite_path) as connection:
        row = connection.execute(
            "SELECT state_json FROM scene_blackboards WHERE world_id = ? AND npc_id = ?",
            ("world-a", "SV001"),
        ).fetchone()
    assert row is not None
    assert json.loads(row[0])["recent_actions"] == ["2", "3", "4", "5", "6"]
    assert json.loads(row[0])["unresolved_questions"] == ["2", "3", "4"]


@pytest.mark.parametrize("emotion", [float("nan"), float("inf")])
def test_scene_blackboard_rejects_non_finite_emotions(emotion: float):
    with pytest.raises(ValidationError):
        SceneBlackboard(emotions={"anger": emotion})
