from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend.memory.phase2_models import NPCObservation, WorldEvent
from backend.agents import build_reaction_prompt

from .models import EphemeralReaction, ReactionBatch
from .pool import PoolClosedError
from .store import EphemeralReactionStore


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
        task_timeout_seconds: float = 8,
        ttl_seconds: float = 6,
        fallback_enabled: bool = True,
    ) -> None:
        self.pool = pool
        self.store = store
        self.persona_provider = persona_provider
        self.observation_provider = observation_provider
        self.blackboard_provider = blackboard_provider
        self.memory_provider = memory_provider
        self.queue_max_size = max(0, queue_max_size)
        self.task_timeout_seconds = max(0.0, task_timeout_seconds)
        self.ttl_seconds = max(0.0, ttl_seconds)
        self.fallback_enabled = fallback_enabled
        self._timed_out: set[str] = set()

    def react(self, event: WorldEvent) -> ReactionBatch:
        observers = list(dict.fromkeys(event.observers))
        batch = ReactionBatch(
            reaction_batch_id=f"rb_{uuid.uuid4().hex}",
            world_id=event.world_id,
            source_event_id=event.event_id,
            observer_npc_ids=observers,
        )
        if not observers:
            return batch.model_copy(update={"status": "completed"})

        # A bounded executor is the explicit queue boundary. Items beyond it
        # receive fallback immediately and cannot consume worker capacity.
        accepted = observers[: self.queue_max_size]
        for npc_id in observers[self.queue_max_size :]:
            self._fallback_put(batch, npc_id)

        workers = max(1, min(len(accepted), int(getattr(self.pool, "size", len(accepted)))))
        executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="reaction")
        futures = {executor.submit(self._run_one, batch, event, npc_id): npc_id for npc_id in accepted}
        done, pending = wait(futures, timeout=self.task_timeout_seconds)
        for future in done:
            npc_id = futures[future]
            try:
                self._put(future.result())
            except Exception:
                self._fallback_put(batch, npc_id)
        for future in pending:
            npc_id = futures[future]
            future.cancel()
            self._timed_out.add(npc_id)
            self._fallback_put(batch, npc_id)
        executor.shutdown(wait=False, cancel_futures=True)
        return batch.model_copy(update={"status": "completed"})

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
            self._put(self._fallback(batch, npc_id))

    def _put(self, reaction: EphemeralReaction) -> None:
        self.store.put(reaction)


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "__dict__"):
        return value.__dict__
    raise TypeError(f"unsupported reaction context value: {type(value)!r}")
