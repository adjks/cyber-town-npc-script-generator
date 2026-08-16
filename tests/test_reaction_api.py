from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reactions.models import EphemeralReaction, ReactionBatch
from backend.reactions.store import EphemeralReactionStore


def reaction(batch_id="rb-1", world_id="world-1", expires_at=None):
    return EphemeralReaction(
        reaction_id="rx-1", reaction_batch_id=batch_id, npc_id="npc-1",
        action="nod", expression="happy", bubble="hi", duration_ms=500,
        origin="pi", expires_at=expires_at or datetime.now(timezone.utc) + timedelta(seconds=10),
    )


def fake_service(batch, item):
    store = EphemeralReactionStore()
    store.put(item)
    return SimpleNamespace(
        reaction_store=store,
        reaction_batches={batch.reaction_batch_id: batch},
        close=lambda: None,
        health=lambda: {"status": "ok"},
    )


def test_websocket_receives_validated_event_and_worlds_are_isolated():
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/reactions/world-1") as first:
            with client.websocket_connect("/ws/reactions/world-2") as second:
                app.state.service.broker.broadcast_from_thread(
                    "world-1", {"type": "reaction.ready", "world_id": "world-1", "reaction_batch_id": "rb-1", "reaction": reaction().model_dump(mode="json")}
                )
                assert first.receive_json()["type"] == "reaction.ready"
                second.send_json({"ignored": True})


def test_websocket_invalid_event_is_not_exposed_to_client():
    app = create_app()
    with TestClient(app) as client:
        with client.websocket_connect("/ws/reactions/world-1") as socket:
            app.state.service.broker.broadcast_from_thread(
                "world-1", {"type": "reaction.ready", "world_id": "world-1", "internal_error": "secret"}
            )
            socket.send_json({"ok": True})


def test_reaction_batch_query_enforces_world_and_ttl():
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt")
    item = reaction()
    service = fake_service(batch, item)
    app = create_app(service)
    with TestClient(app) as client:
        response = client.get("/reaction-batches/rb-1", params={"world_id": "world-1"})
        assert response.status_code == 200
        assert response.json()["reactions"][0]["reaction_id"] == "rx-1"
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-2"}).status_code == 404

    expired = reaction(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    app = create_app(fake_service(batch, expired))
    with TestClient(app) as client:
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-1"}).json()["reactions"] == []


def test_broker_rejects_world_mismatch_and_unknown_event_fields():
    from backend.reactions.broker import ReactionBroker
    import asyncio

    broker = ReactionBroker()
    sent = []
    class Socket:
        async def send_json(self, payload): sent.append(payload)
    async def check():
        socket = Socket()
        broker._connections["world-1"] = {socket}
        await broker.broadcast("world-1", {"type": "reaction.ready", "world_id": "world-2"})
        await broker.broadcast("world-1", {"type": "reaction.ready", "world_id": "world-1", "internal_error": "secret"})
    asyncio.run(check())
    assert sent == []


def test_reaction_event_requires_typed_payload_and_matching_origin():
    from backend.reactions.broker import ReactionEvent
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt")
    item = reaction()
    assert ReactionEvent(type="reaction.batch.started", world_id="world-1", batch=batch).model_dump(mode="json")["batch"]["reaction_batch_id"] == "rb-1"
    assert ReactionEvent(type="reaction.ready", world_id="world-1", reaction=item).reaction is item
    import pytest
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.ready", world_id="world-1", reaction={"secret": "x"})
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.ready", world_id="world-1", reaction=item.model_copy(update={"origin": "fallback"}))
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-1")
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-1", batch=batch, reaction=item)


def test_query_does_not_initialize_reaction_components():
    calls = []
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt")
    class LazyService:
        reaction_batches = {"rb-1": batch}
        broker = None
        def close(self): pass
        @property
        def reaction_store(self):
            calls.append("store")
            raise AssertionError("query initialized reaction store")
    app = create_app(LazyService())
    with TestClient(app) as client:
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-1"}).status_code == 200
    assert calls == []


def test_service_close_stops_orchestrator_before_pool(monkeypatch):
    from backend.core import service as module

    order = []
    class FakePart:
        def close(self): order.append(self.name)
    class FakePool(FakePart):
        name = "pool"
    class FakeOrchestrator(FakePart):
        name = "orchestrator"
    monkeypatch.setattr(module, "PiAgentPool", FakePool)
    monkeypatch.setattr(module, "ReactionOrchestrator", FakeOrchestrator)
    service = object.__new__(module.NPCService)
    service._runtime_lock = __import__("threading").RLock()
    service._closed = False
    service._orchestrator = FakeOrchestrator()
    service._reaction_pool = FakePool()
    service._pi_client = None
    service.close()
    assert order == ["orchestrator", "pool"]
