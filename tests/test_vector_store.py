from pathlib import Path
import sys

import pytest
from qdrant_client import models

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.memory.vector_store import HashEmbeddingProvider, VectorMemoryStore


def test_vector_store_filters_by_player_and_npc(tmp_path: Path):
    store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )

    try:
        store.upsert_memory("m1", "P1", "SV001", "Player likes music.")
        store.upsert_memory("m2", "P2", "SV001", "Other player likes music.")
        results = store.search("P1", "SV001", "music", limit=5)

        assert [item["memory_id"] for item in results] == ["m1"]
        assert results[0] == {
            "memory_id": "m1",
            "player_id": "P1",
            "npc_id": "SV001",
            "world_id": "P1",
            "visibility_scope": "private_memory",
            "epistemic_status": "experienced",
            "confidence": 0.6,
            "lifecycle_status": "active",
            "record_kind": "legacy",
            "text": "Player likes music.",
            "score": pytest.approx(results[0]["score"]),
        }
    finally:
        store.close()


def test_vector_store_uses_composite_point_ids(tmp_path: Path):
    store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )

    try:
        store.upsert_memory("m1", "P1", "SV001", "Player one likes music.")
        store.upsert_memory("m1", "P2", "SV002", "Player two likes music.")

        first_results = store.search("P1", "SV001", "music", limit=5)
        second_results = store.search("P2", "SV002", "music", limit=5)

        assert [item["text"] for item in first_results] == ["Player one likes music."]
        assert [item["text"] for item in second_results] == ["Player two likes music."]
    finally:
        store.close()


def test_vector_store_rejects_existing_collection_with_mismatched_vector_size(
    tmp_path: Path,
):
    qdrant_path = tmp_path / "qdrant"
    first_store = VectorMemoryStore(
        qdrant_path=qdrant_path,
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=16),
    )
    first_store.close()

    with pytest.raises(ValueError, match="vector size"):
        mismatched_store = VectorMemoryStore(
            qdrant_path=qdrant_path,
            collection_name="test_memories",
            embedding_provider=HashEmbeddingProvider(size=32),
        )
        mismatched_store.close()


def test_vector_store_returns_empty_results_for_punctuation_only_query(tmp_path: Path):
    store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )

    try:
        store._search_points = lambda **_: (_ for _ in ()).throw(
            AssertionError("search should not be called for empty query")
        )

        assert store.search("P1", "SV001", " ... !!! ", limit=5) == []
    finally:
        store.close()


def test_vector_store_prevents_private_memories_from_crossing_npc_boundary(
    tmp_path: Path,
):
    store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )

    try:
        store.upsert_memory(
            "m1",
            "P1",
            "SV001",
            "Player shared a private secret.",
            world_id="world-a",
        )

        results = store.search_memories(
            world_id="world-a",
            npc_id="SV002",
            query="secret",
            allowed_scopes={"private_memory", "public_knowledge"},
        )

        assert results == []
    finally:
        store.close()


def test_vector_store_backfills_legacy_payloads_before_searching(tmp_path: Path):
    qdrant_path = tmp_path / "qdrant"
    embedding_provider = HashEmbeddingProvider(size=32)
    initial_store = VectorMemoryStore(
        qdrant_path=qdrant_path,
        collection_name="test_memories",
        embedding_provider=embedding_provider,
    )

    try:
        initial_store.client.upsert(
            collection_name="test_memories",
            points=[
                models.PointStruct(
                    id="00000000-0000-0000-0000-000000000001",
                    vector=embedding_provider.embed("Player one likes music."),
                    payload={
                        "memory_id": "m1",
                        "player_id": "P1",
                        "npc_id": "SV001",
                        "text": "Player one likes music.",
                    },
                ),
                models.PointStruct(
                    id="00000000-0000-0000-0000-000000000002",
                    vector=embedding_provider.embed("Player two likes music."),
                    payload={
                        "memory_id": "m2",
                        "player_id": "P2",
                        "npc_id": "SV001",
                        "text": "Player two likes music.",
                    },
                ),
            ],
            wait=True,
        )
    finally:
        initial_store.close()

    reopened_store = VectorMemoryStore(
        qdrant_path=qdrant_path,
        collection_name="test_memories",
        embedding_provider=embedding_provider,
    )
    try:
        results = reopened_store.search("P1", "SV001", "music")

        assert [item["memory_id"] for item in results] == ["m1"]
        assert results[0]["world_id"] == "P1"
        assert results[0]["visibility_scope"] == "private_memory"
        assert results[0]["epistemic_status"] == "experienced"
        assert results[0]["confidence"] == 0.6
        assert results[0]["lifecycle_status"] == "active"
        assert results[0]["record_kind"] == "legacy"
        assert (
            reopened_store.search_memories(
                world_id="P1",
                npc_id="SV001",
                query="music",
                allowed_scopes={"public_knowledge"},
            )
            == []
        )
    finally:
        reopened_store.close()


def test_vector_store_indexes_phase2_record_payload(tmp_path: Path):
    store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )

    try:
        store.upsert_phase2_record(
            memory_id="atom-1",
            world_id="world-a",
            npc_id="SV001",
            text="Mira said the east bridge closes during neon storms.",
            record_kind="atom",
            memory_type="episodic",
            visibility_scope="private_memory",
            epistemic_status="heard",
            confidence=0.8,
            importance=0.4,
            lifecycle_status="active",
            source_event_id="event-1",
            source_observation_id="obs-1",
            source_actor_id="player-a",
            subject_id="bridge-east",
            predicate="closes_during",
            object_id="neon-storms",
            emotional_valence=-0.2,
            emotion={"curiosity": 0.2},
            dedupe_key="episodic:bridge-storms",
            valid_from="2026-08-16T00:00:00+00:00",
            valid_to=None,
            created_at="2026-08-16T00:00:01+00:00",
            updated_at="2026-08-16T00:00:02+00:00",
            version=2,
        )

        results = store.search_memories(
            world_id="world-a",
            npc_id="SV001",
            query="bridge storms",
            allowed_scopes={"private_memory"},
        )

        assert results[0]["memory_id"] == "atom-1"
        assert results[0]["record_kind"] == "atom"
        assert results[0]["memory_type"] == "episodic"
        assert results[0]["importance"] == 0.4
        assert results[0]["source_event_id"] == "event-1"
        assert results[0]["source_observation_id"] == "obs-1"
        assert results[0]["source_actor_id"] == "player-a"
        assert results[0]["subject_id"] == "bridge-east"
        assert results[0]["predicate"] == "closes_during"
        assert results[0]["object_id"] == "neon-storms"
        assert results[0]["emotional_valence"] == -0.2
        assert results[0]["emotion"] == {"curiosity": 0.2}
        assert results[0]["dedupe_key"] == "episodic:bridge-storms"
        assert results[0]["valid_from"] == "2026-08-16T00:00:00+00:00"
        assert results[0]["valid_to"] is None
        assert results[0]["created_at"] == "2026-08-16T00:00:01+00:00"
        assert results[0]["updated_at"] == "2026-08-16T00:00:02+00:00"
        assert results[0]["version"] == 2
    finally:
        store.close()
