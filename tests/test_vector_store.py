from pathlib import Path
import sys

import pytest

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
