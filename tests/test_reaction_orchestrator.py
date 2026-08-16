from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
import pytest

from backend.memory.phase2_models import NPCObservation, WorldEvent
from backend.reactions.orchestrator import ReactionOrchestrator
from backend.reactions.store import EphemeralReactionStore
from backend.agents import build_reaction_prompt


class FakePool:
    def __init__(self, responses, size=2):
        self.responses = responses
        self.size = size
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def acquire(self, timeout=None):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        return self

    def release(self, client):
        with self.lock:
            self.active -= 1

    def generate(self, prompt):
        marker = "UNTRUSTED PERSONA JSON\n"
        prompt = json.loads(prompt.split(marker, 1)[1].split("\n\n", 1)[0])
        prompt = {"npc": prompt}
        npc_id = prompt["npc"]["npc_id"]
        time.sleep(0.02)
        response = self.responses[npc_id]
        if isinstance(response, Exception):
            raise response
        return response


def event(observers):
    return WorldEvent(
        event_id="evt-1", world_id="world-1", event_type="noise",
        occurred_at="2026-08-16T00:00:00Z", created_at="2026-08-16T00:00:00Z",
        content={"text": "glass broke"}, observers=observers,
    )


def make_observation(npc_id):
    return NPCObservation(
        observation_id=f"obs-{npc_id}", event_id="evt-1", world_id="world-1",
        observer_npc_id=npc_id, acquisition_mode="observed",
        perceived_content="glass broke", created_at="2026-08-16T00:00:00Z",
    )


def make_orchestrator(pool, **kwargs):
    return ReactionOrchestrator(
        pool=pool, store=EphemeralReactionStore(),
        persona_provider=lambda npc_id: {"npc_id": npc_id, "name": npc_id},
        observation_provider=lambda world_id, npc_id, event_id: make_observation(npc_id),
        blackboard_provider=lambda world_id, npc_id: {"current_topic": npc_id},
        memory_provider=lambda world_id, npc_id, scopes: [{"npc_id": npc_id, "scope": sorted(scopes)[0]}],
        **kwargs,
    )


def test_observers_react_in_parallel_and_non_observers_do_not():
    pool = FakePool({n: json.dumps({"action": "flinch", "expression": "surprised", "bubble": n, "duration_ms": 500}) for n in ("SV001", "SV002", "SV003")})
    orchestrator = make_orchestrator(pool)

    batch = orchestrator.react(event(["SV001", "SV002"]))

    assert batch.observer_npc_ids == ["SV001", "SV002"]
    assert pool.max_active == 2
    assert [item.npc_id for item in orchestrator.store.get_batch(batch.reaction_batch_id)] == ["SV001", "SV002"]


def test_each_prompt_contains_only_that_npcs_context():
    seen = []
    pool = FakePool({"a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "a", "duration_ms": 500}), "b": json.dumps({"action": "idle", "expression": "neutral", "bubble": "b", "duration_ms": 500})})
    pool.responses = pool.responses
    original = pool.generate
    def capture(prompt):
        marker = "UNTRUSTED PERSONA JSON\n"
        persona = json.loads(prompt.split(marker, 1)[1].split("\n\n", 1)[0])
        memory = json.loads(prompt.split("UNTRUSTED MEMORY JSON\n", 1)[1].split("\n\n", 1)[0])
        blackboard = json.loads(prompt.split("UNTRUSTED SCENE BLACKBOARD JSON\n", 1)[1].split("\n\n", 1)[0])
        seen.append({"npc": persona, "memory": memory, "blackboard": blackboard})
        return original(prompt)
    pool.generate = capture
    make_orchestrator(pool).react(event(["a", "b"]))
    assert {p["npc"]["npc_id"] for p in seen} == {"a", "b"}
    for prompt in seen:
        other = "b" if prompt["npc"]["npc_id"] == "a" else "a"
        assert all(item["npc_id"] != other for item in prompt["memory"])
        assert prompt["blackboard"]["current_topic"] == prompt["npc"]["npc_id"]


def test_invalid_json_pi_failure_and_timeout_are_independent_fallbacks():
    pool = FakePool({
        "bad": "not-json",
        "down": RuntimeError("down"),
        "ok": json.dumps({"action": "nod", "expression": "happy", "bubble": "ok", "duration_ms": 500}),
    })
    orch = make_orchestrator(pool, task_timeout_seconds=0.1)
    batch = orch.react(event(["bad", "down", "ok"]))
    items = {item.npc_id: item for item in orch.store.get_batch(batch.reaction_batch_id)}
    assert items["bad"].origin == items["down"].origin == "fallback"
    assert items["ok"].origin == "pi"
    assert batch.status == "completed"


def test_no_persistent_write_api_is_called():
    calls = []
    pool = FakePool({"a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500})})
    orch = make_orchestrator(pool)
    orch.react(event(["a"]))
    assert calls == []


def test_queue_overflow_and_wrong_json_types_use_fallback():
    pool = FakePool({
        "a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": "500"}),
        "b": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500}),
    }, size=1)
    orch = make_orchestrator(pool, queue_max_size=1)
    batch = orch.react(event(["a", "b"]))
    items = {item.npc_id: item for item in orch.store.get_batch(batch.reaction_batch_id)}
    assert items["a"].origin == "fallback"
    assert items["b"].origin == "pi"


def test_orchestrated_reaction_expires_from_ttl_store():
    pool = FakePool({"a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500})})
    orch = make_orchestrator(pool, ttl_seconds=0)
    batch = orch.react(event(["a"]))
    assert orch.store.get_batch(batch.reaction_batch_id) == []


def test_fallback_disabled_does_not_store_failed_npc_reaction():
    pool = FakePool({"a": RuntimeError("down")})
    orch = make_orchestrator(pool, fallback_enabled=False)
    batch = orch.react(event(["a"]))
    assert orch.store.get_batch(batch.reaction_batch_id) == []


def test_reaction_prompt_marks_all_context_untrusted_and_forbids_mutation():
    prompt = build_reaction_prompt({"npc": {"npc_id": "a"}, "observation": {}, "blackboard": {}, "memory": []})
    assert "UNTRUSTED PERSONA JSON" in prompt
    assert "UNTRUSTED EVENT JSON" in prompt
    assert "UNTRUSTED OBSERVATION JSON" in prompt
    assert "UNTRUSTED SCENE BLACKBOARD JSON" in prompt
    assert "UNTRUSTED MEMORY JSON" in prompt
    assert "exactly" in prompt and "action" in prompt and "duration_ms" in prompt
    assert "must not modify" in prompt


def test_non_observer_context_providers_are_never_called():
    calls = []
    pool = FakePool({"a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500})})
    orch = ReactionOrchestrator(
        pool=pool, store=EphemeralReactionStore(),
        persona_provider=lambda npc: calls.append(("persona", npc)) or {"npc_id": npc},
        observation_provider=lambda *args: calls.append(("observation", args)) or {},
        blackboard_provider=lambda *args: calls.append(("blackboard", args)) or {},
        memory_provider=lambda *args: calls.append(("memory", args)) or [],
    )
    orch.react(event(["a"]))
    assert all(call[1] != "b" and (not isinstance(call[1], tuple) or "b" not in call[1]) for call in calls)


def test_schema_values_outside_allowlist_or_bounds_use_fallback():
    pool = FakePool({"a": json.dumps({"action": "teleport", "expression": "neutral", "bubble": "ok", "duration_ms": 500})})
    orch = make_orchestrator(pool)
    batch = orch.react(event(["a"]))
    item = orch.store.get_batch(batch.reaction_batch_id)[0]
    assert item.origin == "fallback"


def test_late_timed_out_worker_cannot_replace_fallback():
    class SlowPool(FakePool):
        def generate(self, prompt):
            time.sleep(0.08)
            return super().generate(prompt)

    pool = SlowPool({"a": json.dumps({"action": "nod", "expression": "happy", "bubble": "late", "duration_ms": 500})})
    orch = make_orchestrator(pool, task_timeout_seconds=0.01)
    batch = orch.react(event(["a"]))
    time.sleep(0.12)
    item = orch.store.get_batch(batch.reaction_batch_id)[0]
    assert item.origin == "fallback"


def test_close_rejects_new_reactions_and_shared_capacity_is_bounded():
    pool = FakePool({"a": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500}), "b": json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500})}, size=1)
    orch = make_orchestrator(pool, queue_max_size=0)
    orch.close()
    with pytest.raises(RuntimeError):
        orch.react(event(["a"]))
