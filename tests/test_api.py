from pathlib import Path
import sys

from fastapi.testclient import TestClient
from openai import APIConnectionError
from httpx import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.main import create_app
from backend.provider.pi_rpc import PiRuntimeError


class FakeService:
    def health(self):
        return {"status": "ok"}

    def list_npcs(self):
        return []

    def get_npc(self, npc_id):
        return {"npc_id": npc_id, "name": "Nova"}

    def get_statuses(self):
        return [{"npc_id": "SV001", "name": "Shane", "status": "working"}]

    def get_memories(self, player_id, npc_id):
        return [{"memory_id": "m1", "player_id": player_id, "npc_id": npc_id}]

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


class FakeLLMErrorService(FakeService):
    def chat(self, request):
        raise RuntimeError("langchain_openai is required for chat")


class FakeLLMConnectionErrorService(FakeService):
    def chat(self, request):
        raise APIConnectionError(request=Request("POST", "https://example.test/v1/chat/completions"))


class FakePiErrorService(FakeService):
    def chat(self, request):
        raise PiRuntimeError("local pi failed with secret sk-test-123")


class FakeClosableService(FakeService):
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_health_route():
    client = TestClient(create_app(FakeService()))

    assert client.get("/health").json() == {"status": "ok"}


def test_chat_route():
    client = TestClient(create_app(FakeService()))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 200
    assert response.json()["reply"] == "hello"


def test_chat_runtime_error_returns_frontend_safe_json():
    client = TestClient(create_app(FakeLLMErrorService()))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "LLM not configured"


def test_chat_openai_connection_error_returns_frontend_safe_json():
    client = TestClient(create_app(FakeLLMConnectionErrorService()))

    response = client.post(
        "/chat", json={"npc_id": "SV001", "player_id": "P1", "message": "hello"}
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "LLM connection failed"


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
