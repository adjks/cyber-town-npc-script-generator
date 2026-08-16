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
    class Service:
        settings = Settings(backend_dir=__import__("pathlib").Path.cwd() / "backend", reaction_client_api_key="desktop-key", reaction_stream_secret="stream")
        def world_token(self, world_id): return "world-token"
        def close(self): pass
    app = create_app(Service())
    with TestClient(app) as client:
        assert client.post("/reaction-access/world-1").status_code == 403
        assert client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "wrong"}).status_code == 403
        response = client.post("/reaction-access/world-1", headers={"X-Reaction-Client-Key": "desktop-key"})
        assert response.status_code == 200
        assert response.json()["world_token"] == "world-token"
        assert "expires_at" in response.json()
