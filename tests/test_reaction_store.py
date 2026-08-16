from __future__ import annotations

import pytest

from backend.reactions.models import EphemeralReaction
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
        "expires_at": 20.0,
    }
    values.update(overrides)
    return EphemeralReaction(**values)


def test_reaction_store_expires_results():
    store = EphemeralReactionStore(clock=lambda: 10.0)
    reaction = make_reaction(expires_at=9.0)

    store.put(reaction)

    assert store.get(reaction.reaction_id) is None


def test_reaction_store_returns_unexpired_reactions_by_batch():
    store = EphemeralReactionStore(clock=lambda: 10.0)
    store.put(make_reaction(reaction_id="live", expires_at=11.0))
    store.put(make_reaction(reaction_id="expired", expires_at=10.0))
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
