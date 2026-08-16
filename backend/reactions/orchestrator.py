from __future__ import annotations

import json
import logging
import uuid
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend.memory.phase2_models import NPCObservation, WorldEvent
from backend.agents import build_reaction_prompt

from .models import EphemeralReaction, ReactionBatch
from .pool import PoolClosedError
from .store import EphemeralReactionStore

logger = logging.getLogger(__name__)


class ReactionOrchestrator:
    """Generate isolated, observer-only, ephemeral reactions."""

    def __init__(
        self,
        *,
        pool: Any,
        store: EphemeralReactionStore,
        persona_provider: Callable[[str], Any],
        observation_provider: Callable[..., NPCObservation | Any],
        blackboard_provider: Callable[..., Any],
        memory_provider: Callable[..., Any],
        queue_max_size: int = 32,
        queue_wait_timeout_seconds: float = 0.25,
        task_timeout_seconds: float = 8,
        ttl_seconds: float = 6,
        fallback_enabled: bool = True,
        event_sink: Callable[[str, ReactionBatch, EphemeralReaction | None], None] | None = None,
    ) -> None:
        self.pool = pool
        self.store = store
        self.persona_provider = persona_provider
        self.observation_provider = observation_provider
        self.blackboard_provider = blackboard_provider
        self.memory_provider = memory_provider
        self.queue_max_size = max(0, queue_max_size)
        self.queue_wait_timeout_seconds = max(0.0, queue_wait_timeout_seconds)
        self.task_timeout_seconds = max(0.0, task_timeout_seconds)
        self.ttl_seconds = max(0.0, ttl_seconds)
        self.fallback_enabled = fallback_enabled
        self.event_sink = event_sink
        pool_size = int(getattr(pool, "size", 1))
        self._executor = ThreadPoolExecutor(max_workers=max(1, pool_size), thread_name_prefix="reaction")
        self._capacity = threading.BoundedSemaphore(max(1, pool_size + self.queue_max_size))
        self._closed = False
        self._state_lock = threading.Lock()
        self._active_futures: set[Any] = set()
        self._active_condition = threading.Condition(self._state_lock)

    def react(self, event: WorldEvent, batch: ReactionBatch | None = None) -> ReactionBatch:
        with self._state_lock:
            if self._closed:
                raise RuntimeError("reaction orchestrator is shut down")
        observers = list(dict.fromkeys(event.observers))
        batch = batch or self.create_batch(event, self.task_timeout_seconds, self.ttl_seconds)
        self._emit("reaction.batch.started", batch)
        if not observers:
            completed = self._completed(batch)
            self._emit("reaction.batch.completed", completed)
            return completed

        # A bounded executor is the explicit queue boundary. Items beyond it
        # receive fallback immediately and cannot consume worker capacity.
        accepted = []
        for npc_id in observers:
            if self._capacity.acquire(timeout=self.queue_wait_timeout_seconds):
                accepted.append(npc_id)
            else:
                self._fallback_put(batch, npc_id)
        futures = {}
        for npc_id in accepted:
            try:
                future = self._executor.submit(self._run_one, batch, event, npc_id)
            except Exception:
                self._capacity.release()
                self._fallback_put(batch, npc_id)
                continue
            with self._active_condition:
                self._active_futures.add(future)
            def _finished(done_future, *, capacity=self._capacity):
                capacity.release()
                with self._active_condition:
                    self._active_futures.discard(done_future)
                    self._active_condition.notify_all()
            future.add_done_callback(_finished)
            futures[future] = npc_id
        if not futures:
            completed = self._completed(batch)
            self._emit("reaction.batch.completed", completed)
            return completed
        done, pending = wait(futures, timeout=self.task_timeout_seconds)
        for future in done:
            npc_id = futures[future]
            try:
                self._put(future.result(), batch)
            except Exception:
                self._fallback_put(batch, npc_id)
        for future in pending:
            npc_id = futures[future]
            future.cancel()
            self._fallback_put(batch, npc_id)
        completed = self._completed(batch)
        self._emit("reaction.batch.completed", completed)
        return completed

    @staticmethod
    def create_batch(event: WorldEvent, timeout_seconds: float = 0, ttl_seconds: float = 0) -> ReactionBatch:
        now = datetime.now(timezone.utc)
        return ReactionBatch(
            reaction_batch_id=f"rb_{uuid.uuid4().hex}",
            world_id=event.world_id,
            source_event_id=event.event_id,
            observer_npc_ids=list(dict.fromkeys(event.observers)),
            created_at=now,
            expires_at=now + timedelta(seconds=timeout_seconds + ttl_seconds),
        )

    def _completed(self, batch: ReactionBatch) -> ReactionBatch:
        return batch.model_copy(update={
            "status": "completed",
            "expires_at": datetime.now(timezone.utc) + timedelta(seconds=self.ttl_seconds),
        })

    def _run_one(self, batch: ReactionBatch, event: WorldEvent, npc_id: str) -> EphemeralReaction:
        client = None
        try:
            client = self.pool.acquire(timeout=self.task_timeout_seconds)
            if client is None:
                raise TimeoutError("reaction pool timeout")
            context = self._context(event, npc_id)
            prompt = build_reaction_prompt(context)
            raw = client.generate(prompt) if hasattr(client, "generate") else client.react(prompt)
            payload = json.loads(raw) if isinstance(raw, str) else raw
            return self._validated(batch, npc_id, payload, "pi")
        except (Exception, PoolClosedError):
            raise
        finally:
            if client is not None:
                try:
                    self.pool.release(client)
                except Exception:
                    pass

    def _context(self, event: WorldEvent, npc_id: str) -> dict[str, Any]:
        observation = self.observation_provider(event.world_id, npc_id, event.event_id)
        memory = self.memory_provider(
            event.world_id, npc_id, {"private_memory", "public_knowledge"}
        )
        return {
            "npc": self.persona_provider(npc_id),
            "observation": observation,
            "blackboard": self.blackboard_provider(event.world_id, npc_id),
            "memory": memory,
            "event": {"event_id": event.event_id, "event_type": event.event_type, "content": event.content},
        }

    def _validated(self, batch: ReactionBatch, npc_id: str, payload: Any, origin: str) -> EphemeralReaction:
        if not isinstance(payload, dict) or set(payload) != {"action", "expression", "bubble", "duration_ms"}:
            raise ValueError("reaction output must contain exactly four keys")
        if (
            not isinstance(payload["action"], str)
            or not isinstance(payload["expression"], str)
            or not isinstance(payload["bubble"], str)
            or not isinstance(payload["duration_ms"], int)
            or isinstance(payload["duration_ms"], bool)
        ):
            raise ValueError("reaction output has invalid field types")
        now = datetime.now(timezone.utc)
        return EphemeralReaction(
            reaction_id=f"rx_{uuid.uuid4().hex}", reaction_batch_id=batch.reaction_batch_id,
            npc_id=npc_id, origin=origin, expires_at=now + timedelta(seconds=self.ttl_seconds), **payload
        )

    def _fallback(self, batch: ReactionBatch, npc_id: str) -> EphemeralReaction:
        return self._validated(
            batch, npc_id,
            {"action": "idle", "expression": "neutral", "bubble": "…", "duration_ms": 1000},
            "fallback",
        )

    def _fallback_put(self, batch: ReactionBatch, npc_id: str) -> None:
        if self.fallback_enabled:
            self._put(self._fallback(batch, npc_id), batch)

    def _put(self, reaction: EphemeralReaction, batch: ReactionBatch | None = None) -> None:
        self.store.put(reaction)
        if batch is None:
            return
        self._emit(
            "reaction.fallback" if reaction.origin == "fallback" else "reaction.ready",
            batch,
            reaction,
        )

    def _emit(self, event_type: str, batch: ReactionBatch, reaction: EphemeralReaction | None = None) -> None:
        if self.event_sink is not None:
            try:
                self.event_sink(event_type, batch, reaction)
            except Exception:
                logger.exception("Reaction event sink failed")

    def close(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    @property
    def active_count(self) -> int:
        with self._active_condition:
            return len(self._active_futures)

    def drain(self, timeout: float | None = None) -> bool:
        """Wait for submitted work to finish; running RPCs release clients in finally."""
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._active_condition:
            while self._active_futures:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._active_condition.wait(remaining)
            return True

    shutdown = close


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dict__"):
        return value.__dict__
    raise TypeError(f"unsupported reaction context value: {type(value)!r}")
