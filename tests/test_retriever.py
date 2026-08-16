from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.runtime.retriever import retrieve_evidence


class FakeMemoryStore:
    def __init__(self, records=None, error=None):
        if records is None:
            records = [
                {"speaker": "player", "text": "I like guitars.", "emotion": "friendly"}
            ]
        self.records = records
        self.error = error

    def get_short_memory(self, player_id, npc_id):
        if self.error is not None:
            raise self.error
        return self.records


class FakeVectorStore:
    def __init__(self, records=None, error=None):
        if records is None:
            records = [
                {"memory_id": "m1", "text": "Player asked about music.", "score": 0.9}
            ]
        self.records = records
        self.error = error

    def search(self, player_id, npc_id, query, limit=5):
        if self.error is not None:
            raise self.error
        return self.records


class CapturingVectorStore:
    def __init__(self, records, error=None):
        self.records = records
        self.error = error
        self.call = None

    def search_memories(self, *, world_id, npc_id, query, allowed_scopes, limit):
        self.call = {
            "world_id": world_id,
            "npc_id": npc_id,
            "query": query,
            "allowed_scopes": allowed_scopes,
            "limit": limit,
        }
        if self.error is not None:
            raise self.error
        return self.records


def test_retriever_uses_bounded_vector_search_and_records_knowledge_boundary():
    vector_store = CapturingVectorStore(
        records=[
            {"memory_id": "m1", "text": "Known fact."},
            {"memory_id": "", "text": "No identifier."},
        ]
    )

    result = retrieve_evidence(
        message="what happened?",
        player_id="P1",
        world_id="world-a",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "small_talk", "must": [], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=vector_store,
    )

    assert vector_store.call == {
        "world_id": "world-a",
        "npc_id": "SV002",
        "query": "what happened?",
        "allowed_scopes": {"private_memory", "public_knowledge"},
        "limit": 5,
    }
    assert result["audit"]["knowledge_boundary"] == {
        "enforced": True,
        "world_id": "world-a",
        "npc_id": "SV002",
        "allowed_scopes": ["private_memory", "public_knowledge"],
        "retrieved_memory_ids": ["m1"],
    }


def test_retriever_preserves_phase_two_payload_metadata_and_counts_record_kinds():
    vector_store = CapturingVectorStore(
        records=[
            {
                "memory_id": "atom-1",
                "text": "Rin heard the player plans to visit the arcade.",
                "record_kind": "atom",
                "memory_type": "episodic",
                "epistemic_status": "heard",
                "source_event_id": "evt-1",
                "source_observation_id": "obs-1",
                "confidence": 0.75,
                "importance": 0.6,
                "visibility_scope": "private_memory",
            },
            {
                "memory_id": "scene-1",
                "text": "Compressed subjective summary of arcade talk.",
                "record_kind": "perspective_scene",
                "memory_type": "scene_summary",
                "epistemic_status": "inferred",
                "source_event_id": "evt-2",
            },
            {
                "memory_id": "legacy-1",
                "text": "Legacy memory.",
                "record_kind": "legacy",
            },
        ]
    )

    result = retrieve_evidence(
        message="arcade plans",
        player_id="P1",
        world_id="world-a",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "small_talk"},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=vector_store,
    )

    assert result["evidence"]["long_memory"][0] == {
        "memory_id": "atom-1",
        "text": "Rin heard the player plans to visit the arcade.",
        "record_kind": "atom",
        "memory_type": "episodic",
        "epistemic_status": "heard",
        "source_event_id": "evt-1",
        "source_observation_id": "obs-1",
        "confidence": 0.75,
        "importance": 0.6,
        "visibility_scope": "private_memory",
    }
    assert result["audit"]["record_kind_counts"] == {
        "atom": 1,
        "legacy": 1,
        "perspective_scene": 1,
    }


def test_retriever_audits_modern_vector_search_errors_after_scoped_call():
    vector_store = CapturingVectorStore(
        records=[], error=RuntimeError("scoped vector down secret=sk-test db=C:/prod/app.db")
    )

    result = retrieve_evidence(
        message="what happened?",
        player_id="P1",
        world_id="world-a",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "small_talk", "must": [], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=vector_store,
    )

    assert vector_store.call == {
        "world_id": "world-a",
        "npc_id": "SV002",
        "query": "what happened?",
        "allowed_scopes": {"private_memory", "public_knowledge"},
        "limit": 5,
    }
    assert result["evidence"]["long_memory"] == []
    assert result["audit"]["long_memory_error"] == {
        "code": "long_memory_unavailable",
        "type": "RuntimeError",
    }
    assert "sk-test" not in str(result["audit"])
    assert "C:/prod/app.db" not in str(result["audit"])
    assert result["audit"]["knowledge_boundary"] == {
        "enforced": True,
        "world_id": "world-a",
        "npc_id": "SV002",
        "allowed_scopes": ["private_memory", "public_knowledge"],
        "retrieved_memory_ids": [],
    }


def test_retriever_returns_three_evidence_groups():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Sam plays guitar.", "tags": "music"}],
        route={"slot": "music_chat", "must": ["music"], "forbid": []},
        memory_store=FakeMemoryStore(),
        vector_store=FakeVectorStore(),
    )

    assert result["flags"]["insufficient"] is False
    assert len(result["evidence"]["lore"]) == 1
    assert len(result["evidence"]["short_memory"]) == 1
    assert len(result["evidence"]["long_memory"]) == 1


def test_retriever_normalizes_string_must_and_forbid():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Sam plays guitar.", "tags": "music"}],
        route={"slot": "music_chat", "must": "music", "forbid": "spoiler"},
        memory_store=FakeMemoryStore(),
        vector_store=FakeVectorStore(),
    )

    assert result["audit"]["must"] == ["music"]
    assert result["audit"]["forbid"] == ["spoiler"]
    assert len(result["evidence"]["lore"]) == 1


def test_retriever_matches_tags_when_tags_are_list():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Sam plays guitar.", "tags": ["music", "hobby"]}],
        route={"slot": "music_chat", "must": ["music"], "forbid": []},
        memory_store=FakeMemoryStore(),
        vector_store=FakeVectorStore(),
    )

    assert len(result["evidence"]["lore"]) == 1


def test_retriever_does_not_match_substring_must_term():
    result = retrieve_evidence(
        message="art",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "The party starts at noon.", "tags": []}],
        route={"slot": "festival_info", "must": ["art"], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(records=[]),
    )

    assert result["evidence"]["lore"] == []
    assert result["flags"]["insufficient"] is True


def test_retriever_requires_all_must_terms_to_match():
    result = retrieve_evidence(
        message="music hobby",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Sam plays guitar.", "tags": ["music"]}],
        route={"slot": "music_chat", "must": ["music", "hobby"], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(records=[]),
    )

    assert result["evidence"]["lore"] == []


def test_retriever_does_not_match_phrase_inside_larger_word_sequence():
    result = retrieve_evidence(
        message="art show",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Cart show opens at noon.", "tags": []}],
        route={"slot": "festival_info", "must": ["art show"], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(records=[]),
    )

    assert result["evidence"]["lore"] == []


def test_retriever_does_not_reject_phrase_inside_larger_word_sequence():
    result = retrieve_evidence(
        message="art show",
        player_id="P1",
        npc_id="SV002",
        public_lore=[{"fact": "Cart show opens at noon.", "tags": []}],
        route={"slot": "festival_info", "must": [], "forbid": ["art show"]},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(records=[]),
    )

    assert len(result["evidence"]["lore"]) == 1


def test_retriever_marks_non_generative_slot_insufficient_only_when_all_evidence_missing():
    result = retrieve_evidence(
        message="weather",
        player_id="P1",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "festival_info", "must": ["festival"], "forbid": []},
        memory_store=FakeMemoryStore(records=[{"speaker": "player", "text": "Hi"}]),
        vector_store=FakeVectorStore(records=[]),
    )

    assert result["flags"]["insufficient"] is False
    assert result["audit"]["missing_lore"] is True


def test_retriever_marks_non_generative_slot_sufficient_with_only_long_memory():
    result = retrieve_evidence(
        message="weather",
        player_id="P1",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "festival_info", "must": ["festival"], "forbid": []},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(records=[{"memory_id": "m9", "text": "Past fair."}]),
    )

    assert result["flags"]["insufficient"] is False
    assert result["audit"]["missing_lore"] is True
    assert len(result["evidence"]["long_memory"]) == 1


def test_retriever_captures_short_memory_errors_in_audit():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "festival_info", "must": None, "forbid": None},
        memory_store=FakeMemoryStore(error=RuntimeError("short down secret=sk-test")),
        vector_store=FakeVectorStore(records=[]),
    )

    assert result["evidence"]["short_memory"] == []
    assert result["evidence"]["long_memory"] == []
    assert result["audit"]["short_memory_error"] == {
        "code": "short_memory_unavailable",
        "type": "RuntimeError",
    }
    assert "sk-test" not in str(result["audit"])
    assert result["flags"]["insufficient"] is True


def test_retriever_audits_legacy_vector_search_errors_and_returns_no_long_memory():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "festival_info", "must": None, "forbid": None},
        memory_store=FakeMemoryStore(records=[]),
        vector_store=FakeVectorStore(error=RuntimeError("vector down db=C:/prod/app.db")),
    )

    assert result["evidence"]["long_memory"] == []
    assert result["audit"]["long_memory_error"] == {
        "code": "long_memory_unavailable",
        "type": "RuntimeError",
    }
    assert "C:/prod/app.db" not in str(result["audit"])
    assert result["flags"]["insufficient"] is True


def test_retriever_keeps_long_memory_when_short_memory_backend_fails():
    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=[],
        route={"slot": "festival_info", "must": None, "forbid": None},
        memory_store=FakeMemoryStore(error=RuntimeError("short down")),
        vector_store=FakeVectorStore(
            records=[{"memory_id": "m2", "text": "Player asked about songs."}]
        ),
    )

    assert result["evidence"]["short_memory"] == []
    assert len(result["evidence"]["long_memory"]) == 1
    assert result["audit"]["short_memory_error"] == {
        "code": "short_memory_unavailable",
        "type": "RuntimeError",
    }
    assert "long_memory_error" not in result["audit"]
    assert result["flags"]["insufficient"] is False


def test_retriever_returns_copied_evidence_dicts():
    public_lore = [{"fact": "Sam plays guitar.", "tags": "music"}]
    short_memory = [{"speaker": "player", "text": "I like guitars."}]
    long_memory = [{"memory_id": "m1", "text": "Player asked about music."}]

    result = retrieve_evidence(
        message="music",
        player_id="P1",
        npc_id="SV002",
        public_lore=public_lore,
        route={"slot": "music_chat", "must": ["music"], "forbid": []},
        memory_store=FakeMemoryStore(records=short_memory),
        vector_store=FakeVectorStore(records=long_memory),
    )

    result["evidence"]["lore"][0]["fact"] = "Changed lore"
    result["evidence"]["short_memory"][0]["text"] = "Changed short"
    result["evidence"]["long_memory"][0]["text"] = "Changed long"

    assert public_lore[0]["fact"] == "Sam plays guitar."
    assert short_memory[0]["text"] == "I like guitars."
    assert long_memory[0]["text"] == "Player asked about music."
