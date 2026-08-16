from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol

from backend.memory.phase2_models import MemoryAtom, NPCObservation, PerspectiveScene


class MemoryCurator(Protocol):
    def curate(self, observation: NPCObservation):
        ...


class Phase2VectorStore(Protocol):
    def upsert_phase2_record(self, **kwargs) -> None:
        ...


class MemoryProcessor:
    def __init__(
        self,
        memory_store,
        vector_store: Phase2VectorStore,
        curator: MemoryCurator,
        *,
        max_attempts: int = 3,
        retry_delay_seconds: int = 60,
        retry_backoff_cap_seconds: int = 3600,
        processing_lease_seconds: int = 300,
    ):
        self.memory_store = memory_store
        self.vector_store = vector_store
        self.curator = curator
        self.max_attempts = max_attempts
        self.retry_delay_seconds = retry_delay_seconds
        self.retry_backoff_cap_seconds = retry_backoff_cap_seconds
        self.processing_lease_seconds = processing_lease_seconds

    def drain_pending_jobs(
        self,
        *,
        max_jobs: int = 4,
        now: str | None = None,
    ) -> int:
        processed = 0
        claim_time = now or self._utc_now()
        for _ in range(max_jobs):
            try:
                self._index_unindexed_closed_scenes(indexed_at=claim_time)
            except Exception:
                return processed
            job = self.memory_store.claim_next_job(
                claim_time, lease_seconds=self.processing_lease_seconds
            )
            if job is None:
                break
            processed += 1
            try:
                self._process_job(job, now=claim_time)
            except Exception as exc:
                retry_at = self._retry_time(job, claim_time)
                self.memory_store.retry_job(
                    job.job_id,
                    str(exc),
                    retry_at,
                    max_attempts=self.max_attempts,
                    claimed_at=job.claimed_at,
                )
        return processed

    def _process_job(self, job, *, now: str) -> None:
        observation = self.memory_store.get_observation_for_job(
            job.world_id,
            job.observation_id,
        )
        if observation is None:
            raise ValueError(f"Missing observation for job {job.job_id}")
        event = self.memory_store.get_world_event(
            observation.world_id,
            observation.event_id,
        )
        if event is None:
            raise ValueError(f"Missing world event for job {job.job_id}")

        candidates = self.curator.curate(observation)
        atoms = [
            self.memory_store.upsert_atom(
                world_id=observation.world_id,
                npc_id=observation.observer_npc_id,
                candidate=candidate,
                source_event_id=observation.event_id,
                source_observation_id=observation.observation_id,
            )
            for candidate in candidates
        ]
        active_atoms = [atom for atom in atoms if atom.lifecycle_status == "active"]
        for atom in active_atoms:
            self._index_atom(atom)

        _, closed_scenes = self.memory_store.append_atoms_to_open_scene(
            world_id=observation.world_id,
            npc_id=observation.observer_npc_id,
            location_id=event.location_id,
            atoms=active_atoms,
            now=event.occurred_at or observation.created_at or now,
        )
        for scene in closed_scenes:
            self._index_scene(scene, indexed_at=now)

        self.memory_store.complete_job(job.job_id, claimed_at=job.claimed_at)

    def _index_atom(self, atom: MemoryAtom) -> None:
        self.vector_store.upsert_phase2_record(
            memory_id=atom.memory_id,
            world_id=atom.world_id,
            npc_id=atom.npc_id,
            text=atom.content,
            record_kind="atom",
            memory_type=atom.memory_type,
            visibility_scope=atom.visibility_scope,
            epistemic_status=atom.epistemic_status,
            confidence=atom.confidence,
            importance=atom.importance,
            lifecycle_status=atom.lifecycle_status,
            source_event_id=atom.source_event_id,
            source_observation_id=atom.source_observation_id,
            source_actor_id=atom.source_actor_id,
            subject_id=atom.subject_id,
            predicate=atom.predicate,
            object_id=atom.object_id,
            emotional_valence=atom.emotional_valence,
            emotion=atom.emotion,
            dedupe_key=atom.dedupe_key,
            valid_from=atom.valid_from,
            valid_to=atom.valid_to,
            created_at=atom.created_at,
            updated_at=atom.updated_at,
            version=atom.version,
        )

    def _index_scene(self, scene: PerspectiveScene, *, indexed_at: str) -> None:
        self.vector_store.upsert_phase2_record(
            memory_id=scene.scene_id,
            world_id=scene.world_id,
            npc_id=scene.npc_id,
            text=scene.summary,
            record_kind="perspective_scene",
            memory_type="episodic",
            visibility_scope="private_memory",
            epistemic_status="inferred",
            confidence=0.7,
            importance=0.5,
            lifecycle_status="active",
            source_event_id=None,
            created_at=scene.created_at,
            updated_at=scene.updated_at,
            version=1,
        )
        self.memory_store.mark_scene_indexed(scene.scene_id, indexed_at)

    def _index_unindexed_closed_scenes(self, *, indexed_at: str) -> None:
        for scene in self.memory_store.list_unindexed_closed_scenes():
            self._index_scene(scene, indexed_at=indexed_at)

    def _retry_time(self, job, now: str) -> str:
        parsed = self._parse_utc(now)
        delay_seconds = min(
            self.retry_delay_seconds * (2**job.attempt_count),
            self.retry_backoff_cap_seconds,
        )
        return (parsed + timedelta(seconds=delay_seconds)).isoformat()

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(UTC).replace(microsecond=0).isoformat()

    @staticmethod
    def _parse_utc(value: str) -> datetime:
        normalized = value
        if normalized.endswith("Z"):
            normalized = f"{normalized[:-1]}+00:00"
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).replace(microsecond=0)
