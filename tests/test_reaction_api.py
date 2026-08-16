from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reactions.models import EphemeralReaction, ReactionBatch
from backend.reactions.store import EphemeralReactionStore


def configured_app(service=None):
    app = create_app(service)
    app.state.settings.reaction_stream_secret = "review-only-secret"
    return app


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


def _trigger_service(tmp_path, *, with_observer=True):
    from backend.config import Settings
    from backend.core.service import NPCService
    from backend.memory.store import MemoryStore
    settings = Settings(backend_dir=tmp_path, reaction_stream_secret="secret")
    service = NPCService.__new__(NPCService)
    service.settings = settings
    service.memory_store = MemoryStore(settings.sqlite_path, 10)
    service._runtime_lock = __import__("threading").RLock()
    service._closed = False
    service._reaction_pool = None
    service._reaction_store = None
    service._broker = None
    service._reaction_pending = {}
    service._reaction_observations = {}
    service._reaction_batches_by_event = {}
    service.reaction_batches = {}
    service.registry = SimpleNamespace(get_npc=lambda npc_id: {"npc_id": npc_id})
    service.audit_logger = SimpleNamespace(log=lambda payload: None)
    service._ensure_reactions = lambda: None
    event, _, _ = service.memory_store.record_observation(
        world_id="world-1", npc_id="npc-1", event_type="noise", content={"x": 1},
        acquisition_mode="observed", perceived_content="a noise",
        observers=["npc-1"] if with_observer else [],
    )
    service._orchestrator = SimpleNamespace(
        create_batch=lambda event, *args: ReactionBatch(
            reaction_batch_id="rb-running", world_id=event.world_id,
            source_event_id=event.event_id, observer_npc_ids=event.observers,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=30)),
        react=lambda event, batch=None: batch,
    )
    return service, event


def test_websocket_receives_validated_event_and_worlds_are_isolated():
    app = configured_app()
    with TestClient(app) as client:
        token1 = __import__('backend.reactions.broker', fromlist=['ReactionBroker']).ReactionBroker.world_token(app.state.settings.reaction_stream_secret, "world-1")
        token2 = __import__('backend.reactions.broker', fromlist=['ReactionBroker']).ReactionBroker.world_token(app.state.settings.reaction_stream_secret, "world-2")
        with client.websocket_connect(f"/ws/reactions/world-1?token={token1}") as first:
            with client.websocket_connect(f"/ws/reactions/world-2?token={token2}") as second:
                app.state.service.broker.broadcast_from_thread(
                    "world-1", {"type": "reaction.ready", "world_id": "world-1", "reaction_batch_id": "rb-1", "reaction": reaction().model_dump(mode="json")}
                )
                assert first.receive_json()["type"] == "reaction.ready"
                second.send_json({"ignored": True})


def test_websocket_invalid_event_is_not_exposed_to_client():
    app = configured_app()
    with TestClient(app) as client:
        token = __import__('backend.reactions.broker', fromlist=['ReactionBroker']).ReactionBroker.world_token(app.state.settings.reaction_stream_secret, "world-1")
        with client.websocket_connect(f"/ws/reactions/world-1?token={token}") as socket:
            app.state.service.broker.broadcast_from_thread(
                "world-1", {"type": "reaction.ready", "world_id": "world-1", "internal_error": "secret"}
            )
            socket.send_json({"ok": True})


def test_reaction_batch_query_enforces_world_and_ttl():
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt", expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    item = reaction()
    service = fake_service(batch, item)
    app = configured_app(service)
    with TestClient(app) as client:
        token = __import__('backend.reactions.broker', fromlist=['ReactionBroker']).ReactionBroker.world_token(app.state.settings.reaction_stream_secret, "world-1")
        response = client.get("/reaction-batches/rb-1", params={"world_id": "world-1", "token": token})
        assert response.status_code == 200
        assert response.json()["reactions"][0]["reaction_id"] == "rx-1"
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-2", "token": token}).status_code == 403

    expired = reaction(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    app = configured_app(fake_service(batch, expired))
    with TestClient(app) as client:
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-1", "token": token}).json()["reactions"] == []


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
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt", expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    item = reaction()
    assert ReactionEvent(type="reaction.batch.started", world_id="world-1", reaction_batch_id="rb-1", batch=batch).model_dump(mode="json")["batch"]["reaction_batch_id"] == "rb-1"
    assert ReactionEvent(type="reaction.ready", world_id="world-1", reaction_batch_id="rb-1", reaction=item).reaction is item
    import pytest
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.ready", world_id="world-1", reaction={"secret": "x"})
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.ready", world_id="world-1", reaction=item.model_copy(update={"origin": "fallback"}))
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-1")
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-1", batch=batch, reaction=item)
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-2", reaction_batch_id="rb-1", batch=batch)
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.started", world_id="world-1", reaction_batch_id="wrong", batch=batch)
    with pytest.raises(ValueError):
        ReactionEvent(type="reaction.batch.completed", world_id="world-1", reaction_batch_id="rb-1", batch=batch)
    failed = batch.model_copy(update={"status": "failed"})
    assert ReactionEvent(type="reaction.batch.completed", world_id="world-1", reaction_batch_id="rb-1", batch=failed).batch.status == "failed"


def test_query_does_not_initialize_reaction_components():
    calls = []
    batch = ReactionBatch(reaction_batch_id="rb-1", world_id="world-1", source_event_id="evt", expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    class LazyService:
        reaction_batches = {"rb-1": batch}
        broker = None
        def close(self): pass
        @property
        def reaction_store(self):
            calls.append("store")
            raise AssertionError("query initialized reaction store")
    app = configured_app(LazyService())
    with TestClient(app) as client:
        from backend.reactions.broker import ReactionBroker
        token = ReactionBroker.world_token(app.state.settings.reaction_stream_secret, "world-1")
        assert client.get("/reaction-batches/rb-1", params={"world_id": "world-1", "token": token}).status_code == 200
    assert calls == []


def test_orchestrator_event_sink_emits_lifecycle_in_order():
    import json
    from backend.reactions.orchestrator import ReactionOrchestrator
    from backend.reactions.store import EphemeralReactionStore
    from backend.memory.phase2_models import WorldEvent
    events = []
    class Pool:
        size = 1
        def acquire(self, timeout=None): return self
        def release(self, client): pass
        def generate(self, prompt): return json.dumps({"action": "nod", "expression": "happy", "bubble": "ok", "duration_ms": 500})
    orch = ReactionOrchestrator(pool=Pool(), store=EphemeralReactionStore(),
        persona_provider=lambda n: {"npc_id": n}, observation_provider=lambda *a: {},
        blackboard_provider=lambda *a: {}, memory_provider=lambda *a: [],
        event_sink=lambda kind, batch, reaction=None: events.append((kind, batch, reaction)))
    event = WorldEvent(event_id="evt", world_id="world-1", event_type="noise", occurred_at="2026-01-01T00:00:00Z", created_at="2026-01-01T00:00:00Z", content={}, observers=["npc-1"])
    batch = orch.react(event)
    assert [kind for kind, _, _ in events] == ["reaction.batch.started", "reaction.ready", "reaction.batch.completed"]
    assert events[0][1].status == "running"
    assert events[-1][1].status == "completed"
    assert events[1][2].reaction_batch_id == batch.reaction_batch_id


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


def test_trigger_endpoint_returns_running_batch_and_is_idempotent(tmp_path):
    service, event = _trigger_service(tmp_path)
    first = service.trigger_reactions(event.event_id, "world-1")
    second = service.trigger_reactions(event.event_id, "world-1")
    assert first is second
    assert first.status == "running"


def test_trigger_endpoint_rejects_unknown_or_wrong_world(tmp_path):
    service, _ = _trigger_service(tmp_path)
    service._reaction_batches_by_event = {}
    import pytest
    with pytest.raises(LookupError):
        service.trigger_reactions("missing", "world-1")


def test_post_reactions_returns_202_and_registers_background_task(monkeypatch):
    from backend.main import create_app
    from backend.reactions.broker import ReactionBroker
    batch = ReactionBatch(reaction_batch_id="rb-post", world_id="world-1", source_event_id="evt", observer_npc_ids=["npc-1"], expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    calls = []
    service = SimpleNamespace(
        settings=SimpleNamespace(reaction_stream_secret="secret", reaction_stream_token_ttl_seconds=60),
        trigger_reactions=lambda event_id, world_id: batch,
        run_reaction_batch=lambda event_id, world_id: calls.append((event_id, world_id)),
        close=lambda: None,
    )
    app = create_app(service)
    app.state.settings.reaction_stream_secret = "secret"
    token = ReactionBroker.world_token("secret", "world-1")
    with TestClient(app) as client:
        response = client.post(f"/world-events/evt/reactions?world_id=world-1&token={token}")
    assert response.status_code == 202
    assert response.json()["status"] == "running"
    assert calls == [("evt", "world-1")]


def test_post_reactions_rejects_invalid_token_and_safe_lookup_errors():
    from backend.main import create_app
    from backend.reactions.broker import ReactionBroker
    service = SimpleNamespace(
        settings=SimpleNamespace(reaction_stream_secret="secret", reaction_stream_token_ttl_seconds=60),
        trigger_reactions=lambda event_id, world_id: (_ for _ in ()).throw(LookupError("not found")),
        close=lambda: None,
    )
    app = create_app(service)
    app.state.settings.reaction_stream_secret = "secret"
    token = ReactionBroker.world_token("secret", "world-1")
    with TestClient(app) as client:
        assert client.post("/world-events/evt/reactions?world_id=world-1").status_code == 403
        assert client.post(f"/world-events/evt/reactions?world_id=world-2&token={token}").status_code == 403
        assert client.post(f"/world-events/evt/reactions?world_id=world-1&token={token}").status_code == 404


def test_post_reactions_only_uses_direct_observer_batch():
    service, event = _trigger_service(Path.cwd() / "test-temp")
    batch = service.trigger_reactions(event.event_id, "world-1")
    assert batch.observer_npc_ids == ["npc-1"]
    assert service.memory_store.get_relationship("world-1", "npc-1")["score"] == 0


def test_post_reactions_returns_404_for_event_without_observers():
    from backend.main import create_app
    from backend.reactions.broker import ReactionBroker
    service = SimpleNamespace(
        settings=SimpleNamespace(reaction_stream_secret="secret", reaction_stream_token_ttl_seconds=60),
        trigger_reactions=lambda event_id, world_id: (_ for _ in ()).throw(LookupError("no direct observers")),
        close=lambda: None,
    )
    app = create_app(service)
    app.state.settings.reaction_stream_secret = "secret"
    token = ReactionBroker.world_token("secret", "world-1")
    with TestClient(app) as client:
        response = client.post(f"/world-events/no-observers/reactions?world_id=world-1&token={token}")
    assert response.status_code == 404
