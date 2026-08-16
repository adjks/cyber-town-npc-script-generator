from pathlib import Path
import sys
import builtins
import importlib.util
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.main import create_app
from backend.provider.pi_rpc import PiRuntimeError


class FakeService:
    def __init__(self, *, memory_phase2_enabled=True):
        self.drained = []
        self.settings = type(
            "Settings", (), {"memory_phase2_enabled": memory_phase2_enabled}
        )()

    def health(self):
        return {"status": "ok"}

    def list_npcs(self):
        return []

    def get_npc(self, npc_id):
        return {"npc_id": npc_id, "name": "Nova"}

    def get_statuses(self):
        return [{"npc_id": "SV001", "name": "Shane", "status": "working"}]

    def get_memories(self, player_id, npc_id):
        return [
            {
                "memory_id": "atom-1",
                "player_id": player_id,
                "npc_id": npc_id,
                "record_kind": "atom",
                "memory_type": "episodic",
                "epistemic_status": "heard",
                "source_event_id": "evt-1",
                "source_actor_id": "player",
                "confidence": 0.75,
            },
            {
                "memory_id": "legacy-1",
                "player_id": player_id,
                "npc_id": npc_id,
                "record_kind": "legacy",
            },
        ]

    def get_relationship(self, player_id, npc_id):
        return {
            "score": 1,
            "level": "acquaintance",
            "last_delta": 1,
            "reason": "normal",
        }

    def chat(self, request):
        return {
            "npc_id": request.npc_id,
            "player_id": request.player_id,
            "reply": "hello",
            "emotion": "neutral",
            "slot": "small_talk",
            "relationship": {
                "score": 1,
                "level": "acquaintance",
                "last_delta": 1,
                "reason": "normal",
            },
            "evidence": {"lore": [], "short_memory": [], "long_memory": []},
            "audit": {},
        }

    def drain_memory_jobs(self, max_jobs=None):
        self.drained.append(max_jobs)


class FakeLLMErrorService(FakeService):
    def chat(self, request):
        raise RuntimeError("langchain_openai is required for chat")


class FakePiErrorService(FakeService):
    def chat(self, request):
        raise PiRuntimeError("local pi failed with secret sk-test-123")


class FakeDrainErrorService(FakeService):
    def drain_memory_jobs(self, max_jobs=None):
        self.drained.append(max_jobs)
        raise RuntimeError("worker down with secret sk-test-123")


class FakeClosableService(FakeService):
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_main_import_does_not_require_openai_package(monkeypatch):
    real_import = builtins.__import__

    def reject_openai(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "openai" or name.startswith("openai."):
            raise ModuleNotFoundError("No module named 'openai'")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", reject_openai)
    module_path = Path(__file__).resolve().parents[1] / "backend" / "main.py"
    spec = importlib.util.spec_from_file_location("backend_main_without_openai", module_path)
    module = importlib.util.module_from_spec(spec)

    spec.loader.exec_module(module)

    assert module.create_app


def test_create_app_lazily_builds_one_service_under_concurrent_requests(monkeypatch):
    import backend.main as main_module

    workers = 8
    start = threading.Barrier(workers)

    class ObservableService(FakeService):
        instances = []

        def __init__(self, settings):
            self.settings = settings
            ObservableService.instances.append(self)
            threading.Event().wait(0.02)

    monkeypatch.setattr(main_module, "NPCService", ObservableService)
    app = create_app(service=None)

    list_npcs_endpoint = next(route.endpoint for route in app.routes if route.path == "/npcs")

    def request_npcs():
        start.wait(timeout=5)
        return list_npcs_endpoint()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(lambda _: request_npcs(), range(workers)))

    assert results == [[]] * workers
    assert len(ObservableService.instances) == 1
    assert app.state.service is ObservableService.instances[0]


def test_health_route():
    client = TestClient(create_app(FakeService()))

    assert client.get("/health").json() == {"status": "ok"}


def test_chat_route():
    service = FakeService()
    client = TestClient(create_app(service))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "hello"
    assert service.drained == [None]


def test_chat_route_skips_background_worker_when_phase_two_disabled():
    service = FakeService(memory_phase2_enabled=False)
    client = TestClient(create_app(service))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "hello"
    assert service.drained == []


def test_chat_background_worker_errors_do_not_change_response(caplog):
    service = FakeDrainErrorService()
    client = TestClient(create_app(service))

    caplog.set_level("WARNING", logger="backend.main")
    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "hello"
    assert service.drained == [None]
    assert "Memory worker drain failed after chat response" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "sk-test-123" not in caplog.text
    assert "worker down" not in caplog.text


def test_chat_runtime_error_still_raises_for_non_pi_failures():
    client = TestClient(create_app(FakeLLMErrorService()))

    try:
        client.post(
            "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
        )
    except RuntimeError as exc:
        assert "langchain_openai" in str(exc)
    else:
        raise AssertionError("Expected non-Pi RuntimeError to propagate")


def test_chat_pi_runtime_error_returns_safe_503_without_diagnostics():
    client = TestClient(create_app(FakePiErrorService()))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["error"] == "Pi runtime unavailable"
    assert "sk-test-123" not in str(detail)
    assert "local pi failed" not in str(detail)


def test_app_shutdown_closes_service_runtime():
    service = FakeClosableService()

    with TestClient(create_app(service)):
        assert service.closed is False

    assert service.closed is True


def test_status_route_is_not_shadowed_by_npc_id_route():
    client = TestClient(create_app(FakeService()))

    response = client.get("/npcs/status")

    assert response.status_code == 200
    assert response.json()[0]["status"] == "working"


def test_relationship_and_memory_routes():
    client = TestClient(create_app(FakeService()))

    memories = client.get("/npcs/SV001/memories?player_id=P1")
    relationship = client.get("/npcs/SV001/relationship?player_id=P1")

    assert memories.json()[0]["player_id"] == "P1"
    assert relationship.json()["level"] == "acquaintance"


def test_memory_route_returns_phase_two_metadata_before_legacy_records():
    client = TestClient(create_app(FakeService()))

    memories = client.get("/npcs/SV001/memories?player_id=P1").json()

    assert [memory["record_kind"] for memory in memories] == ["atom", "legacy"]
    assert memories[0]["memory_type"] == "episodic"
    assert memories[0]["epistemic_status"] == "heard"
    assert memories[0]["source_event_id"] == "evt-1"
    assert memories[0]["source_actor_id"] == "player"
    assert memories[0]["confidence"] == 0.75
