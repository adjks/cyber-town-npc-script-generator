from __future__ import annotations

import threading
import logging
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any

try:
    from backend.agents import NPCAgentRuntime
    from backend.config import Settings
    from backend.core.pipeline import DialoguePipeline
    from backend.core.registry import NPCRegistry
    from backend.logging_utils.audit_logger import AuditLogger
    from backend.logging_utils.dialogue_logger import DialogueLogger
    from backend.memory.curator import RuleBasedMemoryCurator
    from backend.memory.processor import MemoryProcessor
    from backend.memory.store import MemoryStore
    from backend.memory.vector_store import HashEmbeddingProvider, VectorMemoryStore
    from backend.models import ChatRequest
    from backend.provider.pi_rpc import PiRpcClient, PiRuntimeError
    from backend.reactions.broker import ReactionBroker
    from backend.reactions.orchestrator import ReactionOrchestrator
    from backend.reactions.pool import PiAgentPool
    from backend.reactions.store import EphemeralReactionStore
    from backend.reactions.models import ReactionBatch
    from backend.town.batch_generator import BatchStatusGenerator
    from backend.town.relationship_manager import RelationshipManager
    from backend.town.state_manager import TownStateManager
except ImportError:
    from agents import NPCAgentRuntime
    from config import Settings
    from core.pipeline import DialoguePipeline
    from core.registry import NPCRegistry
    from logging_utils.audit_logger import AuditLogger
    from logging_utils.dialogue_logger import DialogueLogger
    from memory.curator import RuleBasedMemoryCurator
    from memory.processor import MemoryProcessor
    from memory.store import MemoryStore
    from memory.vector_store import HashEmbeddingProvider, VectorMemoryStore
    from models import ChatRequest
    from provider.pi_rpc import PiRpcClient, PiRuntimeError
    from reactions.broker import ReactionBroker
    from reactions.orchestrator import ReactionOrchestrator
    from reactions.pool import PiAgentPool
    from reactions.store import EphemeralReactionStore
    from reactions.models import ReactionBatch
    from town.batch_generator import BatchStatusGenerator
    from town.relationship_manager import RelationshipManager
    from town.state_manager import TownStateManager

logger = logging.getLogger(__name__)


class NPCService:
    def __init__(
        self,
        settings: Settings,
        agent_runtime: Any | None = None,
    ):
        self.settings = settings
        self.registry = NPCRegistry.from_file(settings.data_path)
        self.memory_store = MemoryStore(
            settings.sqlite_path, settings.short_memory_limit
        )
        self.vector_store = VectorMemoryStore(
            settings.qdrant_path,
            settings.qdrant_collection,
            HashEmbeddingProvider(),
        )
        self.relationship_manager = RelationshipManager(self.memory_store)
        self.memory_processor = MemoryProcessor(
            self.memory_store,
            self.vector_store,
            RuleBasedMemoryCurator(),
            processing_lease_seconds=settings.memory_worker_lease_seconds,
        )
        self._agent_runtime = agent_runtime
        self._pi_client = None
        self._runtime_lock = threading.RLock()
        self._closed = False
        self._reaction_pool = None
        self._reaction_store = None
        self._orchestrator = None
        self._broker = None
        self.reaction_batches = {}
        self._reaction_batches_by_event = {}
        self._reaction_pending = {}
        self._reaction_observations = {}
        self.dialogue_logger = DialogueLogger(settings.logs_dir)
        self.audit_logger = AuditLogger(settings.logs_dir)
        self.state_manager = TownStateManager(
            self.registry, BatchStatusGenerator(agent_runtime)
        )

    @property
    def agent_runtime(self) -> Any:
        if self._agent_runtime is None:
            with self._runtime_lock:
                if self._agent_runtime is None:
                    if self._closed:
                        raise PiRuntimeError("Pi NPC service is closed")
                    if self._pi_client is None:
                        self._pi_client = PiRpcClient(self.settings)
                    self._agent_runtime = NPCAgentRuntime.from_settings(
                        self.settings, pi_client=self._pi_client
                    )
        return self._agent_runtime

    def health(self) -> dict[str, str]:
        return {"status": "ok"}

    def list_npcs(self):
        return self.registry.list_npcs()

    def get_npc(self, npc_id: str):
        return self.registry.get_npc(npc_id)

    def chat(self, request: ChatRequest):
        pipeline = DialoguePipeline(
            registry=self.registry,
            memory_store=self.memory_store,
            vector_store=self.vector_store,
            relationship_manager=self.relationship_manager,
            agent_runtime=self.agent_runtime,
            dialogue_logger=self.dialogue_logger,
            audit_logger=self.audit_logger,
            memory_phase2_enabled=self.settings.memory_phase2_enabled,
        )
        return pipeline.chat(request.npc_id, request.player_id, request.message)

    def drain_memory_jobs(self, max_jobs: int | None = None) -> int:
        job_limit = max_jobs
        if job_limit is None:
            job_limit = self.settings.memory_worker_max_jobs
        return self.memory_processor.drain_pending_jobs(max_jobs=job_limit)

    def get_statuses(self):
        return self.state_manager.get_statuses()

    def get_memories(self, player_id: str, npc_id: str) -> list[dict[str, Any]]:
        legacy_memories = [
            dict(record)
            for record in self.memory_store.list_long_memories(player_id, npc_id)
        ]
        for record in legacy_memories:
            record.setdefault("record_kind", "legacy")

        if not self.settings.memory_phase2_enabled:
            return legacy_memories

        phase2_memories = [
            self._atom_to_memory_record(atom)
            for atom in self.memory_store.list_active_atoms(player_id, npc_id)
        ]
        phase2_ids = {
            record["memory_id"] for record in phase2_memories if record.get("memory_id")
        }
        unique_legacy_memories = [
            record
            for record in legacy_memories
            if not record.get("memory_id") or record["memory_id"] not in phase2_ids
        ]
        return [*phase2_memories, *unique_legacy_memories]

    @staticmethod
    def _atom_to_memory_record(atom: Any) -> dict[str, Any]:
        return {
            "memory_id": atom.memory_id,
            "player_id": atom.world_id,
            "npc_id": atom.npc_id,
            "text": atom.content,
            "source": "phase2_atom",
            "emotion": "neutral",
            "created_at": atom.created_at,
            "record_kind": "atom",
            "memory_type": atom.memory_type,
            "epistemic_status": atom.epistemic_status,
            "source_event_id": atom.source_event_id,
            "source_observation_id": atom.source_observation_id,
            "source_actor_id": atom.source_actor_id,
            "subject_id": atom.subject_id,
            "predicate": atom.predicate,
            "object_id": atom.object_id,
            "confidence": atom.confidence,
            "importance": atom.importance,
            "emotional_valence": atom.emotional_valence,
            "emotion": atom.emotion,
            "visibility_scope": atom.visibility_scope,
            "lifecycle_status": atom.lifecycle_status,
            "version": atom.version,
            "dedupe_key": atom.dedupe_key,
            "valid_from": atom.valid_from,
            "valid_to": atom.valid_to,
            "updated_at": atom.updated_at,
        }

    def get_relationship(self, player_id: str, npc_id: str):
        return self.relationship_manager.get(player_id, npc_id)

    @property
    def broker(self) -> ReactionBroker:
        with self._runtime_lock:
            if self._closed:
                raise PiRuntimeError("Pi NPC service is closed")
            if self._broker is None:
                self._broker = ReactionBroker()
            return self._broker

    def world_token(self, world_id: str, now: int | None = None) -> str:
        return ReactionBroker.world_token(
            self.settings.reaction_stream_secret,
            world_id,
            self.settings.reaction_stream_token_ttl_seconds,
            now=now,
        )

    def _ensure_reactions(self) -> None:
        with self._runtime_lock:
            if self._closed:
                raise PiRuntimeError("Pi NPC service is closed")
            if self._orchestrator is not None:
                return
            self._reaction_store = EphemeralReactionStore()
            self._reaction_pool = PiAgentPool(
                self.settings.pi_reaction_pool_size,
                lambda: PiRpcClient(self.settings),
            )
            self._orchestrator = ReactionOrchestrator(
                pool=self._reaction_pool,
                store=self._reaction_store,
                persona_provider=lambda npc_id: self.registry.get_npc(npc_id),
                observation_provider=self._reaction_observation,
                blackboard_provider=self._reaction_blackboard,
                memory_provider=self._reaction_memory,
                queue_max_size=self.settings.reaction_queue_max_size,
                queue_wait_timeout_seconds=getattr(self.settings, "reaction_queue_wait_timeout_seconds", 0.25),
                task_timeout_seconds=self.settings.reaction_task_timeout_seconds,
                ttl_seconds=self.settings.reaction_ttl_seconds,
                fallback_enabled=self.settings.reaction_fallback_enabled,
                event_sink=self._on_reaction_event,
            )

    def _reaction_observation(self, world_id: str, npc_id: str, event_id: str):
        with self._runtime_lock:
            observation = getattr(self, "_reaction_observations", {}).get((world_id, event_id, npc_id))
        return observation or {}

    def _clear_reaction_observations(self, world_id: str, event_id: str) -> None:
        with self._runtime_lock:
            observations = getattr(self, "_reaction_observations", {})
            for key in [key for key in observations if key[:2] == (world_id, event_id)]:
                observations.pop(key, None)

    def _reaction_blackboard(self, world_id: str, npc_id: str) -> dict[str, Any]:
        board = self.memory_store.get_scene_blackboard(world_id, npc_id)
        return board.model_dump(mode="json") if board is not None else {}

    def _reaction_memory(self, world_id: str, npc_id: str, allowed_scopes: set[str]) -> list[dict[str, Any]]:
        allowed = {"private_memory", "public_knowledge"}.intersection(allowed_scopes)
        atoms = [atom for atom in self.memory_store.list_active_atoms(world_id, npc_id)
                 if atom.lifecycle_status == "active" and atom.visibility_scope in allowed]
        atoms.sort(key=lambda atom: (atom.importance, atom.created_at), reverse=True)
        return [
            {"memory_id": atom.memory_id, "content": atom.content, "memory_type": atom.memory_type,
             "epistemic_status": atom.epistemic_status, "confidence": atom.confidence,
             "importance": atom.importance, "visibility_scope": atom.visibility_scope,
             "source_event_id": atom.source_event_id, "source_observation_id": atom.source_observation_id}
            for atom in atoms[:5]
        ]

    def trigger_reactions(self, event_id: str, world_id: str):
        """Create a running batch from persisted direct observations only."""
        self._purge_reaction_batches()
        event = self.memory_store.get_world_event(world_id, event_id)
        if event is None:
            raise LookupError("world event not found")
        observations = self.memory_store.list_observations_for_event(world_id, event_id)
        by_npc = {item.observer_npc_id: item for item in observations}
        observer_ids = [npc_id for npc_id in event.observers if npc_id in by_npc]
        if not observer_ids:
            raise LookupError("world event has no direct observers")
        event = event.model_copy(update={"observers": observer_ids})
        key = (world_id, event_id)
        with self._runtime_lock:
            existing = self._reaction_batches_by_event.get(key)
            if existing is not None and existing.status == "running":
                return existing
            observations = getattr(self, "_reaction_observations", None)
            if observations is None:
                observations = self._reaction_observations = {}
            for observation_key in [key for key in observations if key[:2] == (world_id, event_id)]:
                observations.pop(observation_key, None)
            observations.update({
                (world_id, event_id, npc_id): by_npc[npc_id] for npc_id in observer_ids
            })
            self._ensure_reactions()
            create_batch = getattr(self._orchestrator, "create_batch", None)
            if create_batch:
                try:
                    batch = create_batch(event, self.settings.reaction_task_timeout_seconds, self.settings.reaction_ttl_seconds)
                except TypeError:
                    batch = create_batch(event)
            else:
                batch = ReactionBatch(
                reaction_batch_id=f"rb_{uuid.uuid4().hex}", world_id=world_id,
                source_event_id=event_id, observer_npc_ids=observer_ids,
                expires_at=datetime.now(timezone.utc) + timedelta(seconds=self.settings.reaction_task_timeout_seconds + self.settings.reaction_ttl_seconds),
                )
            minimum_expiry = datetime.now(timezone.utc) + timedelta(
                seconds=self.settings.reaction_task_timeout_seconds + self.settings.reaction_ttl_seconds
            )
            if batch.expires_at <= batch.created_at or batch.expires_at <= datetime.now(timezone.utc):
                batch = batch.model_copy(update={"expires_at": minimum_expiry})
            self.reaction_batches[batch.reaction_batch_id] = batch
            self._reaction_batches_by_event[key] = batch
            self._reaction_pending[key] = event
            self._audit_reaction("batch_started", batch)
            return batch

    def run_reaction_batch(self, event_id: str, world_id: str) -> None:
        key = (world_id, event_id)
        with self._runtime_lock:
            event = self._reaction_pending.pop(key, None)
            batch = self._reaction_batches_by_event.get(key)
            orchestrator = self._orchestrator
        if event is None or batch is None or orchestrator is None:
            return
        try:
            completed = orchestrator.react(event, batch=batch)
            with self._runtime_lock:
                self.reaction_batches[completed.reaction_batch_id] = completed
                self._reaction_batches_by_event[key] = completed
                self._clear_reaction_observations(world_id, event_id)
            self._audit_reaction("batch_terminal", completed)
        except Exception as exc:
            logger.exception("Reaction batch failed: event_id=%s", event_id)
            failed = batch.model_copy(update={
                "status": "failed",
                "expires_at": datetime.now(timezone.utc) + timedelta(seconds=self.settings.reaction_ttl_seconds),
            })
            with self._runtime_lock:
                self.reaction_batches[batch.reaction_batch_id] = failed
                self._reaction_batches_by_event[key] = failed
                self._clear_reaction_observations(world_id, event_id)
            self._on_reaction_event("reaction.batch.completed", failed)
            self._audit_reaction("batch_terminal", failed, error_type=type(exc).__name__)

    def _purge_reaction_batches(self, now: datetime | None = None) -> None:
        current = now or datetime.now(timezone.utc)
        with self._runtime_lock:
            expired_ids = {batch.reaction_batch_id for batch in self.reaction_batches.values()
                           if batch.expires_at <= current}
            for batch_id in expired_ids:
                self.reaction_batches.pop(batch_id, None)
            for key, batch in list(self._reaction_batches_by_event.items()):
                if batch.reaction_batch_id in expired_ids or batch.expires_at <= current:
                    self._reaction_batches_by_event.pop(key, None)
                    self._reaction_pending.pop(key, None)
                    self._clear_reaction_observations(*key)

    def _audit_reaction(self, event: str, batch: Any, *, error_type: str | None = None, reaction: Any | None = None) -> None:
        payload = {"event": event, "reaction_batch_id": batch.reaction_batch_id, "world_id": batch.world_id,
                   "status": batch.status, "observer_count": len(batch.observer_npc_ids)}
        if error_type:
            payload["error_type"] = error_type
        if reaction is not None:
            payload["origin"] = reaction.origin
            payload["duration_ms"] = reaction.duration_ms
        try:
            self.audit_logger.log({"reaction": payload})
        except Exception:
            logger.warning("Reaction audit write failed: event=%s", event)

    @property
    def reaction_store(self) -> EphemeralReactionStore:
        self._ensure_reactions()
        return self._reaction_store

    def get_existing_reaction_store(self):
        return self._reaction_store

    def get_existing_reaction_batch(self, batch_id: str):
        self._purge_reaction_batches()
        return self.reaction_batches.get(batch_id)

    @property
    def orchestrator(self) -> ReactionOrchestrator:
        self._ensure_reactions()
        return self._orchestrator

    def react(self, event: Any):
        """Run an observer reaction; orchestrator emits lifecycle events."""
        self._purge_reaction_batches()
        self._ensure_reactions()
        batch = self._orchestrator.react(event)
        self.reaction_batches[batch.reaction_batch_id] = batch
        return batch

    def _on_reaction_event(self, event_type: str, batch: Any, reaction: Any = None) -> None:
        with self._runtime_lock:
            if event_type.endswith("started"):
                self.reaction_batches[batch.reaction_batch_id] = batch
            elif event_type.endswith("completed"):
                self.reaction_batches[batch.reaction_batch_id] = batch
        payload = {
            "type": event_type,
            "world_id": batch.world_id,
            "reaction_batch_id": batch.reaction_batch_id,
            "batch": batch.model_dump(mode="json") if event_type.startswith("reaction.batch.") else None,
            "reaction": reaction.model_dump(mode="json") if reaction is not None else None,
        }
        self.broker.broadcast_from_thread(batch.world_id, payload)
        if reaction is not None:
            self._audit_reaction("reaction", batch, reaction=reaction)

    async def aclose(self) -> None:
        components = self._detach_reaction_components()
        orchestrator, pool, broker, pi_client = components
        if broker is not None:
            await broker.close()
        self._shutdown_reaction_components(orchestrator, pool, broker, pi_client, broker_closed=True)

    def close(self) -> None:
        components = self._detach_reaction_components()
        self._shutdown_reaction_components(*components)

    def _detach_reaction_components(self):
        with self._runtime_lock:
            if self._closed:
                return (None, None, None, None)
            self._closed = True
            orchestrator = self._orchestrator
            pool = self._reaction_pool
            broker = getattr(self, "_broker", None)
            pi_client = self._pi_client
            self._orchestrator = None
            self._reaction_pool = None
            self._broker = None
            self._pi_client = None
            self._agent_runtime = None
        return orchestrator, pool, broker, pi_client

    def _shutdown_reaction_components(self, orchestrator, pool, broker, pi_client, *, broker_closed=False):
        if orchestrator is not None:
            orchestrator.close()
            drain = getattr(orchestrator, "drain", None)
            if drain is not None:
                timeout = float(getattr(self.settings, "reaction_task_timeout_seconds", 8)) + 0.25
                if not drain(timeout=timeout):
                    logger.warning("Reaction orchestrator drain timed out; pool shutdown may retain leased clients")
        if pool is not None:
            pool.close()
        if broker is not None and not broker_closed:
            try:
                import asyncio
                loop = getattr(broker, "_loop", None)
                if loop is not None and not loop.is_closed():
                    asyncio.run_coroutine_threadsafe(broker.close(), loop)
            except Exception:
                pass
        if pi_client is not None:
            shutdown = getattr(pi_client, "shutdown", None)
            if shutdown is not None:
                shutdown()
            else:
                pi_client.close()
