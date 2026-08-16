from __future__ import annotations

import pytest
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import threading

from backend.reactions.models import EphemeralReaction, ReactionBatch
from backend.reactions.store import EphemeralReactionStore


def make_reaction(**overrides) -> EphemeralReaction:
    values = {
        "reaction_id": "rx-1",
        "reaction_batch_id": "batch-1",
        "npc_id": "npc-1",
        "action": "turn_toward",
        "expression": "surprised",
        "bubble": "刚才那是什么？",
        "duration_ms": 3500,
        "origin": "pi",
        "status": "ready",
        "expires_at": datetime(2026, 1, 1, 0, 0, 20, tzinfo=timezone.utc),
    }
    values.update(overrides)
    return EphemeralReaction(**values)


def test_reaction_store_expires_results():
    now = datetime(2026, 1, 1, 0, 0, 10, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)
    reaction = make_reaction(expires_at=datetime(2026, 1, 1, 0, 0, 9, tzinfo=timezone.utc))

    store.put(reaction)

    assert store.get(reaction.reaction_id) is None


def test_reaction_store_returns_unexpired_reactions_by_batch():
    now = datetime(2026, 1, 1, 0, 0, 10, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)
    store.put(make_reaction(reaction_id="live", expires_at=now.replace(second=11)))
    store.put(make_reaction(reaction_id="expired", expires_at=now))
    store.put(make_reaction(reaction_id="other", reaction_batch_id="batch-2"))

    assert [item.reaction_id for item in store.get_batch("batch-1")] == ["live"]


def test_reaction_model_rejects_unknown_action_and_expression():
    with pytest.raises(ValueError):
        make_reaction(action="teleport")
    with pytest.raises(ValueError):
        make_reaction(expression="secret")


def test_reaction_model_enforces_bubble_and_duration_bounds():
    with pytest.raises(ValueError):
        make_reaction(bubble="x" * 121)
    with pytest.raises(ValueError):
        make_reaction(duration_ms=99)
    with pytest.raises(ValueError):
        make_reaction(duration_ms=10001)


def test_reaction_model_rejects_naive_timestamps():
    with pytest.raises(ValueError, match="timezone"):
        make_reaction(expires_at=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="timezone"):
        ReactionBatch(
            reaction_batch_id="batch-1",
            world_id="world-1",
            source_event_id="event-1",
            created_at=datetime(2026, 1, 1),
            expires_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        )

    with pytest.raises(ValueError, match="expires_at"):
        ReactionBatch(reaction_batch_id="batch-2", world_id="world-1", source_event_id="event-1")


def test_reaction_store_uses_utc_expiration_boundary():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)
    store.put(make_reaction(expires_at=now))
    assert store.get("rx-1") is None


def test_reaction_store_batch_order_is_stable_and_duplicate_id_overwrites():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)
    store.put(make_reaction(reaction_id="z", npc_id="npc-2", expires_at=now.replace(second=1)))
    store.put(make_reaction(reaction_id="a", npc_id="npc-1", expires_at=now.replace(second=1)))
    store.put(make_reaction(reaction_id="z", npc_id="npc-3", expires_at=now.replace(second=1)))
    assert [item.npc_id for item in store.get_batch("batch-1")] == ["npc-1", "npc-3"]


def test_reaction_store_supports_concurrent_put_and_get():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)

    def put(index: int) -> None:
        store.put(make_reaction(reaction_id=f"rx-{index}", npc_id=f"npc-{index}", expires_at=now.replace(second=1)))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(put, range(20)))
        results = list(pool.map(store.get, [f"rx-{index}" for index in range(20)]))
    assert all(results)


def test_batch_read_uses_complete_snapshot_while_put_overlaps():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = EphemeralReactionStore(clock=lambda: now)
    store.put(make_reaction(reaction_id="first", npc_id="npc-1", expires_at=now.replace(second=1)))
    entered = threading.Event()
    release = threading.Event()

    class PausingDict(dict):
        def values(self):
            iterator = super().values()
            first = True
            for item in iterator:
                if first:
                    first = False
                    entered.set()
                    assert release.wait(2)
                yield item

    store._items = PausingDict(store._items)

    with ThreadPoolExecutor(max_workers=2) as pool:
        reader = pool.submit(store.get_batch, "batch-1")
        assert entered.wait(2)
        writer = pool.submit(
            store.put,
            make_reaction(reaction_id="second", npc_id="npc-2", expires_at=now.replace(second=1)),
        )
        release.set()
        assert [item.reaction_id for item in reader.result()] == ["first"]
        writer.result()
    assert [item.reaction_id for item in store.get_batch("batch-1")] == ["first", "second"]
