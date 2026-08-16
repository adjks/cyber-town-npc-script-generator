from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.memory.curator import RuleBasedMemoryCurator
from backend.memory.phase2_models import AtomCandidate, NPCObservation
from backend.memory.processor import MemoryProcessor
from backend.memory.store import MemoryStore
from backend.memory.vector_store import HashEmbeddingProvider, VectorMemoryStore
from backend.runtime.retriever import retrieve_evidence


def _observation(text: str) -> NPCObservation:
    return NPCObservation(
        observation_id="obs-1",
        event_id="event-1",
        world_id="world-a",
        observer_npc_id="SV001",
        acquisition_mode="heard",
        source_actor_id="player-a",
        perceived_content=text,
        confidence=0.8,
        emotion={"curiosity": 0.2},
        created_at="2026-08-16T00:00:00+00:00",
    )


def test_rule_based_curator_skips_low_quality_observations():
    curator = RuleBasedMemoryCurator()

    assert curator.curate(_observation("Ok.")) == []
    assert curator.curate(_observation("Hello!")) == []
    assert curator.curate(_observation("Hello there!")) == []
    assert curator.curate(_observation("I can't help with that.")) == []


def test_rule_based_curator_emits_episodic_candidate_for_specific_content():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation("Mira said the east bridge closes during neon storms.")
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.memory_type == "episodic"
    assert candidate.content == "Mira said the east bridge closes during neon storms."
    assert candidate.epistemic_status == "heard"
    assert candidate.source_actor_id == "player-a"
    assert candidate.confidence == 0.8
    assert candidate.emotion == {"curiosity": 0.2}
    assert (
        candidate.dedupe_key
        == "episodic:mira-said-the-east-bridge-closes-during-neon-storms"
    )


def test_rule_based_curator_adds_up_to_three_promise_candidates():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation(
            "I promise to bring a battery. I will repair your drone. "
            "I promise to return at midnight. I will sing loudly."
        )
    )

    assert [candidate.memory_type for candidate in candidates] == [
        "episodic",
        "promise",
        "promise",
    ]
    assert [
        candidate.content for candidate in candidates if candidate.memory_type == "promise"
    ] == [
        "I promise to bring a battery",
        "I will repair your drone",
    ]


def test_rule_based_curator_keeps_distinct_unicode_dedupe_keys():
    curator = RuleBasedMemoryCurator()

    first = curator.curate(_observation("阿岚说东桥今晚关闭。"))[0]
    second = curator.curate(_observation("阿岚说西桥今晚关闭。"))[0]

    assert first.dedupe_key
    assert second.dedupe_key
    assert first.dedupe_key != second.dedupe_key
    assert "阿岚说东桥今晚关闭" in first.dedupe_key


def test_rule_based_curator_detects_chinese_promises_without_word_boundary():
    curator = RuleBasedMemoryCurator()

    candidates = curator.curate(
        _observation("我答应明天带来电池。还答应帮你修好无人机。")
    )

    assert [candidate.memory_type for candidate in candidates] == [
        "episodic",
        "promise",
        "promise",
    ]
    assert [
        candidate.content for candidate in candidates if candidate.memory_type == "promise"
    ] == [
        "我答应明天带来电池",
        "还答应帮你修好无人机",
    ]


def _build_stores(tmp_path: Path) -> tuple[MemoryStore, VectorMemoryStore]:
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    vector_store = VectorMemoryStore(
        qdrant_path=tmp_path / "qdrant",
        collection_name="test_memories",
        embedding_provider=HashEmbeddingProvider(size=32),
    )
    return store, vector_store


def test_processor_indexes_atom_and_updates_npc_scene(tmp_path: Path):
    store, vector_store = _build_stores(tmp_path)
    try:
        event, _, job = store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="kiosk",
            acquisition_mode="heard",
            source_actor_id="player-a",
            perceived_content="Mira said the east bridge closes during neon storms.",
            confidence=0.8,
            emotion={"curiosity": 0.2},
        )

        processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())

        assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1
        atoms = store.list_active_atoms("world-a", "SV001")
        scene = store.get_open_scene("world-a", "SV001")

        assert store.get_job(job.job_id).status == "completed"
        assert len(atoms) == 1
        assert scene is not None
        assert scene.location_id == "kiosk"
        assert scene.evidence_memory_ids == [atoms[0].memory_id]
        results = vector_store.search_memories(
            world_id="world-a",
            npc_id="SV001",
            query="bridge storms",
            allowed_scopes={"private_memory"},
        )
        assert results[0]["record_kind"] == "atom"
        assert results[0]["memory_type"] == "episodic"
        assert results[0]["importance"] == 0.4
        assert results[0]["source_event_id"] == event.event_id
        assert (
            vector_store.search_memories(
                world_id="world-a",
                npc_id="SV002",
                query="bridge storms",
                allowed_scopes={"private_memory"},
            )
            == []
        )
    finally:
        vector_store.close()


def test_processor_indexes_full_atom_metadata_for_retrieval(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    event, observation, job = store.record_observation(
        world_id="world-a",
        npc_id="SV001",
        event_type="dialogue_turn",
        location_id="kiosk",
        acquisition_mode="heard",
        source_actor_id="player-a",
        perceived_content="Mira said the east bridge closes during neon storms.",
        confidence=0.8,
        emotion={"curiosity": 0.2},
    )

    class FullMetadataCurator:
        def curate(self, observation: NPCObservation):
            return [
                AtomCandidate(
                    memory_type="belief",
                    content=observation.perceived_content,
                    subject_id="bridge-east",
                    predicate="closes_during",
                    object_id="neon-storms",
                    epistemic_status="heard",
                    source_actor_id=observation.source_actor_id,
                    confidence=observation.confidence,
                    importance=0.65,
                    emotional_valence=-0.2,
                    emotion=observation.emotion,
                    visibility_scope="private_memory",
                    dedupe_key="belief:bridge-east-closes-during-neon-storms",
                )
            ]

    class SearchableVectorStore:
        def __init__(self):
            self.records = []
            self.calls = []

        def upsert_phase2_record(self, **kwargs):
            self.records.append(dict(kwargs))

        def search_memories(self, *, world_id, npc_id, query, allowed_scopes, limit):
            self.calls.append(
                {
                    "world_id": world_id,
                    "npc_id": npc_id,
                    "allowed_scopes": allowed_scopes,
                    "limit": limit,
                }
            )
            return [
                dict(record)
                for record in self.records
                if record["world_id"] == world_id
                and record["npc_id"] == npc_id
                and record["visibility_scope"] in allowed_scopes
                and record["lifecycle_status"] == "active"
            ][:limit]

    vector_store = SearchableVectorStore()
    processor = MemoryProcessor(store, vector_store, FullMetadataCurator())

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1
    atom = store.list_active_atoms("world-a", "SV001")[0]
    result = retrieve_evidence(
        message="bridge storms",
        player_id="player-a",
        world_id="world-a",
        npc_id="SV001",
        public_lore=[],
        route={"slot": "small_talk"},
        memory_store=store,
        vector_store=vector_store,
    )

    retrieved = result["evidence"]["long_memory"][0]
    assert store.get_job(job.job_id).status == "completed"
    assert retrieved["memory_id"] == atom.memory_id
    assert retrieved["record_kind"] == "atom"
    assert retrieved["memory_type"] == "belief"
    assert retrieved["epistemic_status"] == "heard"
    assert retrieved["source_event_id"] == event.event_id
    assert retrieved["source_observation_id"] == observation.observation_id
    assert retrieved["source_actor_id"] == "player-a"
    assert retrieved["subject_id"] == "bridge-east"
    assert retrieved["predicate"] == "closes_during"
    assert retrieved["object_id"] == "neon-storms"
    assert retrieved["confidence"] == 0.8
    assert retrieved["importance"] == 0.65
    assert retrieved["emotional_valence"] == -0.2
    assert retrieved["emotion"] == {"curiosity": 0.2}
    assert retrieved["visibility_scope"] == "private_memory"
    assert retrieved["lifecycle_status"] == "active"
    assert retrieved["version"] == 1
    assert retrieved["dedupe_key"] == "belief:bridge-east-closes-during-neon-storms"
    assert retrieved["valid_from"] == atom.valid_from
    assert retrieved["valid_to"] == atom.valid_to
    assert retrieved["created_at"] == atom.created_at
    assert retrieved["updated_at"] == atom.updated_at
    assert result["audit"]["record_kind_counts"] == {"atom": 1}
    assert vector_store.calls[0]["world_id"] == "world-a"
    assert vector_store.calls[0]["npc_id"] == "SV001"
    assert vector_store.calls[0]["allowed_scopes"] == {
        "private_memory",
        "public_knowledge",
    }


def test_processor_closes_scene_on_location_change_and_indexes_closed_scene(
    tmp_path: Path,
):
    store, vector_store = _build_stores(tmp_path)
    try:
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content="Mira said the east bridge closes during neon storms.",
        )
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="arcade",
            acquisition_mode="heard",
            perceived_content="Rin said the arcade opens after midnight.",
        )

        processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())
        assert processor.drain_pending_jobs(max_jobs=2, now="2099-01-01T00:10:00Z") == 2

        closed_scenes = store.list_closed_scenes("world-a", "SV001")
        open_scene = store.get_open_scene("world-a", "SV001")

        assert len(closed_scenes) == 1
        assert closed_scenes[0].location_id == "kiosk"
        assert closed_scenes[0].status == "closed"
        assert open_scene is not None
        assert open_scene.location_id == "arcade"
        results = vector_store.search_memories(
            world_id="world-a",
            npc_id="SV001",
            query="east bridge",
            allowed_scopes={"private_memory"},
        )
        assert any(result["record_kind"] == "perspective_scene" for result in results)
    finally:
        vector_store.close()


def test_processor_closes_scene_after_thirty_minutes_idle(tmp_path: Path):
    store, vector_store = _build_stores(tmp_path)
    try:
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            occurred_at="2026-08-16T00:00:00Z",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content="Mira said the east bridge closes during neon storms.",
        )
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            occurred_at="2026-08-16T00:31:00Z",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content="Rin said the arcade opens after midnight.",
        )

        processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())
        assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1
        assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1

        closed_scenes = store.list_closed_scenes("world-a", "SV001")
        open_scene = store.get_open_scene("world-a", "SV001")

        assert len(closed_scenes) == 1
        assert len(closed_scenes[0].evidence_memory_ids) == 1
        assert open_scene is not None
        assert len(open_scene.evidence_memory_ids) == 1
        results = vector_store.search_memories(
            world_id="world-a",
            npc_id="SV001",
            query="east bridge",
            allowed_scopes={"private_memory"},
        )
        assert any(result["record_kind"] == "perspective_scene" for result in results)
    finally:
        vector_store.close()


def test_processor_closes_backfilled_scene_by_event_time_not_worker_time(
    tmp_path: Path,
):
    store, vector_store = _build_stores(tmp_path)
    try:
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            occurred_at="2026-08-16T00:00:00Z",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content="Mira said the east bridge closes during neon storms.",
        )
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            occurred_at="2026-08-16T00:31:00Z",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content="Rin said the arcade opens after midnight.",
        )

        processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())

        assert processor.drain_pending_jobs(max_jobs=2, now="2099-01-01T00:00:00Z") == 2

        closed_scenes = store.list_closed_scenes("world-a", "SV001")
        open_scene = store.get_open_scene("world-a", "SV001")

        assert len(closed_scenes) == 1
        assert closed_scenes[0].ended_at == "2026-08-16T00:31:00+00:00"
        assert open_scene is not None
        assert open_scene.started_at == "2026-08-16T00:31:00+00:00"
    finally:
        vector_store.close()


def test_processor_closes_scene_after_ten_atoms(tmp_path: Path):
    store, vector_store = _build_stores(tmp_path)
    try:
        for index in range(10):
            store.record_observation(
                world_id="world-a",
                npc_id="SV001",
                event_type="dialogue_turn",
                location_id="kiosk",
                acquisition_mode="heard",
                perceived_content=f"Mira logged bridge closure detail number {index}.",
            )

        processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())

        assert processor.drain_pending_jobs(max_jobs=10, now="2099-01-01T00:00:00Z") == 10

        closed_scenes = store.list_closed_scenes("world-a", "SV001")

        assert len(closed_scenes) == 1
        assert len(closed_scenes[0].evidence_memory_ids) == 10
        assert store.get_open_scene("world-a", "SV001") is None
        results = vector_store.search_memories(
            world_id="world-a",
            npc_id="SV001",
            query="closure detail",
            allowed_scopes={"private_memory"},
        )
        assert any(result["record_kind"] == "perspective_scene" for result in results)
    finally:
        vector_store.close()


def test_processor_retries_closed_scene_indexing_after_first_failure(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    for index in range(10):
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content=f"Mira logged bridge closure detail number {index}.",
        )

    class FlakySceneVectorStore:
        def __init__(self):
            self.failed_scene_once = False
            self.indexed_records = []

        def upsert_phase2_record(self, **kwargs):
            if (
                kwargs["record_kind"] == "perspective_scene"
                and not self.failed_scene_once
            ):
                self.failed_scene_once = True
                raise RuntimeError("scene vector down")
            self.indexed_records.append(kwargs)

    vector_store = FlakySceneVectorStore()
    processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())

    assert processor.drain_pending_jobs(max_jobs=10, now="2099-01-01T00:00:00Z") == 10
    assert store.list_closed_scenes("world-a", "SV001")
    assert any(
        store.get_job(job_id).status == "retryable"
        for job_id in _list_job_ids(store)
    )

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:01:00Z") == 1

    closed_scene_ids = [
        scene.scene_id for scene in store.list_closed_scenes("world-a", "SV001")
    ]
    indexed_scene_ids = [
        record["memory_id"]
        for record in vector_store.indexed_records
        if record["record_kind"] == "perspective_scene"
    ]
    assert indexed_scene_ids == closed_scene_ids
    assert all(store.get_job(job_id).status == "completed" for job_id in _list_job_ids(store))


def test_processor_compensates_unindexed_closed_scenes_before_claiming_job(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    for index in range(10):
        store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content=f"Mira logged bridge closure detail number {index}.",
        )

    class FlakySceneVectorStore:
        def __init__(self):
            self.failed_scene_once = False
            self.indexed_records = []

        def upsert_phase2_record(self, **kwargs):
            if (
                kwargs["record_kind"] == "perspective_scene"
                and not self.failed_scene_once
            ):
                self.failed_scene_once = True
                raise RuntimeError("scene vector down")
            self.indexed_records.append(kwargs)

    vector_store = FlakySceneVectorStore()
    processor = MemoryProcessor(store, vector_store, RuleBasedMemoryCurator())

    assert processor.drain_pending_jobs(max_jobs=10, now="2099-01-01T00:00:00Z") == 10

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:30Z") == 0

    closed_scene_ids = [
        scene.scene_id for scene in store.list_closed_scenes("world-a", "SV001")
    ]
    indexed_scene_ids = [
        record["memory_id"]
        for record in vector_store.indexed_records
        if record["record_kind"] == "perspective_scene"
    ]
    assert indexed_scene_ids == closed_scene_ids


def test_processor_does_not_retry_unprocessed_job_when_scene_compensation_fails(
    tmp_path: Path,
):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    jobs = []
    for index in range(11):
        _, _, job = store.record_observation(
            world_id="world-a",
            npc_id="SV001",
            event_type="dialogue_turn",
            location_id="kiosk",
            acquisition_mode="heard",
            perceived_content=f"Mira logged bridge closure detail number {index}.",
        )
        jobs.append(job)

    class PersistentlyFailingSceneVectorStore:
        def upsert_phase2_record(self, **kwargs):
            if kwargs["record_kind"] == "perspective_scene":
                raise RuntimeError("scene vector still down")

    processor = MemoryProcessor(
        store,
        PersistentlyFailingSceneVectorStore(),
        RuleBasedMemoryCurator(),
    )

    assert processor.drain_pending_jobs(max_jobs=10, now="2099-01-01T00:00:00Z") == 10
    assert store.list_closed_scenes("world-a", "SV001")

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:01:00Z") == 0

    eleventh = store.get_job(jobs[10].job_id)
    assert eleventh.status == "pending"
    assert eleventh.attempt_count == 0
    assert eleventh.last_error is None


def test_processor_retries_job_when_vector_indexing_fails(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = store.record_observation(
        world_id="world-a",
        npc_id="SV001",
        event_type="dialogue_turn",
        acquisition_mode="heard",
        perceived_content="Mira said the east bridge closes during neon storms.",
    )

    class FailingVectorStore:
        def upsert_phase2_record(self, **kwargs):
            raise RuntimeError("vector down")

    processor = MemoryProcessor(store, FailingVectorStore(), RuleBasedMemoryCurator())

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1
    retried = store.get_job(job.job_id)
    assert retried.status == "retryable"
    assert retried.attempt_count == 1
    assert retried.last_error == "vector down"


def test_processor_uses_exponential_retry_backoff(tmp_path: Path):
    store = MemoryStore(tmp_path / "town.db", short_limit=10)
    _, _, job = store.record_observation(
        world_id="world-a",
        npc_id="SV001",
        event_type="dialogue_turn",
        acquisition_mode="heard",
        perceived_content="Mira said the east bridge closes during neon storms.",
    )

    class FailingVectorStore:
        def upsert_phase2_record(self, **kwargs):
            raise RuntimeError("vector down")

    processor = MemoryProcessor(
        store,
        FailingVectorStore(),
        RuleBasedMemoryCurator(),
        retry_delay_seconds=60,
    )

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:00:00Z") == 1
    first_retry = store.get_job(job.job_id)
    assert first_retry.available_at == "2099-01-01T00:01:00+00:00"

    assert processor.drain_pending_jobs(max_jobs=1, now="2099-01-01T00:01:00Z") == 1
    second_retry = store.get_job(job.job_id)
    assert second_retry.available_at == "2099-01-01T00:03:00+00:00"
    assert second_retry.attempt_count == 2


def _list_job_ids(store: MemoryStore) -> list[str]:
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT job_id FROM memory_processing_jobs ORDER BY created_at ASC, job_id ASC"
        ).fetchall()
    return [row["job_id"] for row in rows]
