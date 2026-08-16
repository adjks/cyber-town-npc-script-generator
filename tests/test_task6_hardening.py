import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.reactions.orchestrator import ReactionOrchestrator
from backend.reactions.store import EphemeralReactionStore
from backend.reactions.models import ReactionBatch


PAYLOAD = json.dumps({"action": "idle", "expression": "neutral", "bubble": "ok", "duration_ms": 500})


class BlockingPool:
    size = 1
    def __init__(self):
        self.started = threading.Event()
        self.release_gate = threading.Event()
        self.released = 0
    def acquire(self, timeout=None):
        return self
    def release(self, client):
        self.released += 1
    def generate(self, prompt):
        self.started.set()
        self.release_gate.wait(2)
        return PAYLOAD
    def close(self):
        self.release_gate.set()


def make_orch(pool, **kw):
    return ReactionOrchestrator(
        pool=pool, store=EphemeralReactionStore(),
        persona_provider=lambda n: {"npc_id": n}, observation_provider=lambda *a: {},
        blackboard_provider=lambda *a: {}, memory_provider=lambda *a: [], **kw)


def event():
    from backend.memory.phase2_models import WorldEvent
    return WorldEvent(event_id="evt", world_id="world", event_type="noise",
        occurred_at="2026-01-01T00:00:00Z", created_at="2026-01-01T00:00:00Z",
        content={}, observers=["a", "b"])


def test_queue_wait_timeout_and_active_drain():
    pool = BlockingPool()
    orch = make_orch(pool, queue_max_size=1, queue_wait_timeout_seconds=0.01, task_timeout_seconds=0.02)
    batch = orch.react(event())
    assert orch.active_count >= 1
    pool.release_gate.set()
    assert orch.drain(timeout=1)
    assert orch.active_count == 0
    assert pool.released == 1
    orch.close()


def test_settings_expose_task6_defaults():
    settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend")
    assert settings.reaction_queue_wait_timeout_seconds == 0.25
    assert settings.reaction_client_api_key == ""


def test_reaction_access_requires_local_client_key():
    from backend.reactions.broker import ReactionBroker
    class Service:
        settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend", reaction_client_api_key="desktop-key", reaction_stream_secret="stream")
        def world_token(self, world_id): return ReactionBroker.world_token("stream", world_id)
        def close(self): pass
    app = create_app(Service())
    with TestClient(app) as client:
        assert client.post("/reaction-access/world-1").status_code == 403
        assert client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "wrong"}).status_code == 403
        response = client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "desktop-key"})
        assert response.status_code == 200
        assert ReactionBroker.verify_world_token("stream", "world-1", response.json()["world_token"])
        assert "expires_at" in response.json()


def test_observation_updates_are_scoped_to_each_event():
    from backend.core.service import NPCService
    service = object.__new__(NPCService)
    service._runtime_lock = threading.RLock()
    service._reaction_observations = {
        ("world", "event-a", "npc-a"): {"content": "a"},
        ("world", "event-b", "npc-b"): {"content": "b"},
    }
    with service._runtime_lock:
        for key in [key for key in service._reaction_observations if key[:2] == ("world", "event-a")]:
            service._reaction_observations.pop(key)
        service._reaction_observations.update({
            ("world", "event-a", "npc-a"): {"content": "new-a"},
        })
    assert service._reaction_observation("world", "npc-a", "event-a")["content"] == "new-a"
    assert service._reaction_observation("world", "npc-b", "event-b")["content"] == "b"


def test_service_close_drains_orchestrator_before_pool_close():
    from backend.core.service import NPCService
    order = []
    class Part:
        def __init__(self, name): self.name = name
        def close(self): order.append(self.name)
    class Orchestrator(Part):
        def drain(self, timeout): order.append(("drain", timeout)); return True
    service = object.__new__(NPCService)
    service._runtime_lock = threading.RLock(); service._closed = False; service._pi_client = None
    service.settings = SimpleNamespace(reaction_task_timeout_seconds=0.1)
    service._orchestrator = Orchestrator("orchestrator")
    service._reaction_pool = Part("pool"); service._broker = None
    service.close()
    assert order == ["orchestrator", ("drain", pytest.approx(0.35)), "pool"]


def test_reaction_routes_use_injected_service_auth_settings():
    from backend.reactions.broker import ReactionBroker
    from backend.reactions.models import ReactionBatch
    settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend",
                        reaction_stream_secret="service-secret", reaction_stream_token_ttl_seconds=60,
                        reaction_client_api_key="desktop")
    batch = ReactionBatch(reaction_batch_id="rb-auth", world_id="world-1", source_event_id="evt",
                          expires_at=datetime.now(timezone.utc) + timedelta(seconds=30))
    service = SimpleNamespace(settings=settings, reaction_batches={"rb-auth": batch},
                              reaction_store=None, broker=__import__("backend.reactions.broker", fromlist=["ReactionBroker"]).ReactionBroker(),
                              world_token=lambda world_id: ReactionBroker.world_token(settings.reaction_stream_secret, world_id),
                              trigger_reactions=lambda event_id, world_id: batch,
                              run_reaction_batch=lambda event_id, world_id: None, close=lambda: None)
    app = create_app(service)
    app.state.settings.reaction_stream_secret = "app-secret"
    service_token = ReactionBroker.world_token("service-secret", "world-1")
    app_token = ReactionBroker.world_token("app-secret", "world-1")
    with TestClient(app) as client:
        assert client.get("/reaction-batches/rb-auth", params={"world_id": "world-1", "token": service_token}).status_code == 200
        assert client.get("/reaction-batches/rb-auth", params={"world_id": "world-1", "token": app_token}).status_code == 403
        assert client.post("/world-events/evt/reactions", params={"world_id": "world-1", "token": service_token}).status_code == 202
        assert client.post("/world-events/evt/reactions", params={"world_id": "world-1", "token": app_token}).status_code == 403
        with client.websocket_connect(f"/ws/reactions/world-1?token={service_token}"):
            pass
        with pytest.raises(Exception):
            with client.websocket_connect(f"/ws/reactions/world-1?token={app_token}"):
                pass


def test_reaction_access_rejects_malformed_issued_token():
    settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend",
                        reaction_client_api_key="desktop", reaction_stream_secret="service-secret")
    service = SimpleNamespace(settings=settings, world_token=lambda world_id: "malformed", close=lambda: None)
    app = create_app(service)
    with TestClient(app) as client:
        assert client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "desktop"}).status_code == 503


@pytest.mark.parametrize("issued", [
    "1234.not-hex",
    "1234." + "a" * 64 + ".extra",
    "1234." + "a" * 63,
    "1." + "a" * 64,
])
def test_reaction_access_rejects_tokens_without_valid_signature(issued):
    settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend",
                        reaction_client_api_key="desktop", reaction_stream_secret="service-secret")
    service = SimpleNamespace(settings=settings, world_token=lambda world_id: issued, close=lambda: None)
    app = create_app(service)
    with TestClient(app) as client:
        assert client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "desktop"}).status_code == 503


def test_orchestrator_submit_failure_releases_capacity():
    pool = BlockingPool()
    orch = make_orch(pool, queue_max_size=0)
    class FailingExecutor:
        def submit(self, *args, **kwargs):
            orch.close()
            raise RuntimeError("executor closed")
        def shutdown(self, **kwargs): pass
    orch._executor = FailingExecutor()
    batch = orch.react(event())
    assert orch.active_count == 0
    assert orch._capacity.acquire(blocking=False)
    orch._capacity.release()
    assert orch.store.get_batch(batch.reaction_batch_id)


def test_service_close_releases_runtime_lock_before_component_close():
    from backend.core.service import NPCService
    lock_seen = []
    class Orchestrator:
        def close(self):
            acquired = service._runtime_lock.acquire(blocking=False); lock_seen.append(acquired)
            if acquired: service._runtime_lock.release()
        def drain(self, timeout): return True
    class Pool:
        def close(self):
            acquired = service._runtime_lock.acquire(blocking=False); lock_seen.append(acquired)
            if acquired: service._runtime_lock.release()
    service = object.__new__(NPCService)
    service._runtime_lock = threading.Lock(); service._closed = False; service._pi_client = None
    service.settings = SimpleNamespace(reaction_task_timeout_seconds=0.1)
    service._orchestrator = Orchestrator(); service._reaction_pool = Pool(); service._broker = None
    service.close()
    assert lock_seen == [True, True]


def test_service_aclose_closes_components_once_and_in_order():
    import asyncio
    from backend.core.service import NPCService
    order = []
    class Broker:
        async def close(self): order.append("broker")
    class Orchestrator:
        def close(self): order.append("orchestrator")
        def drain(self, timeout): order.append("drain"); return True
    class Pool:
        def close(self): order.append("pool")
    class Pi:
        def shutdown(self): order.append("pi")
    service = object.__new__(NPCService)
    service._runtime_lock = threading.Lock(); service._closed = False
    service.settings = SimpleNamespace(reaction_task_timeout_seconds=0.1)
    service._orchestrator = Orchestrator(); service._reaction_pool = Pool()
    service._broker = Broker(); service._pi_client = Pi()
    service._agent_runtime = object()
    asyncio.run(service.aclose())
    asyncio.run(service.aclose())
    service.close()
    assert order == ["broker", "orchestrator", "drain", "pool", "pi"]
