from pathlib import Path
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings
from backend.agents import NPCAgentRuntime
from backend.core import service as service_module
from backend.core.service import NPCService
from backend.provider.pi_rpc import PiRuntimeError

TEST_BACKEND_DIR = Path.cwd() / "backend"


class FakePiClient:
    instances = []
    init_delay_seconds = 0

    def __init__(self, settings):
        self.settings = settings
        self.closed = False
        self.shutdown_called = False
        FakePiClient.instances.append(self)
        if FakePiClient.init_delay_seconds:
            time.sleep(FakePiClient.init_delay_seconds)

    def close(self):
        self.closed = True

    def shutdown(self):
        self.shutdown_called = True
        self.closed = True


class FakeRuntime:
    instances = []

    def __init__(self, pi_client):
        self.pi_client = pi_client
        FakeRuntime.instances.append(self)

    @classmethod
    def from_settings(cls, settings, pi_client=None):
        return cls(pi_client)


class FakeBatchStatusGenerator:
    def __init__(self, agent_runtime):
        self.agent_runtime = agent_runtime


class FakeStateManager:
    def __init__(self, registry, generator):
        self.registry = registry
        self.generator = generator


def patch_service_dependencies(monkeypatch):
    monkeypatch.setattr(service_module.NPCRegistry, "from_file", lambda path: object())
    monkeypatch.setattr(service_module, "MemoryStore", lambda *args, **kwargs: object())
    monkeypatch.setattr(service_module, "VectorMemoryStore", lambda *args, **kwargs: object())
    monkeypatch.setattr(service_module, "RelationshipManager", lambda *args, **kwargs: object())
    monkeypatch.setattr(service_module, "DialogueLogger", lambda *args, **kwargs: object())
    monkeypatch.setattr(service_module, "AuditLogger", lambda *args, **kwargs: object())
    monkeypatch.setattr(service_module, "BatchStatusGenerator", FakeBatchStatusGenerator)
    monkeypatch.setattr(service_module, "TownStateManager", FakeStateManager)
    monkeypatch.setattr(service_module, "PiRpcClient", FakePiClient)
    monkeypatch.setattr(service_module, "NPCAgentRuntime", FakeRuntime)


def test_service_reuses_one_pi_client_for_runtime_and_status_generator(monkeypatch):
    FakePiClient.instances = []
    FakePiClient.init_delay_seconds = 0
    FakeRuntime.instances = []
    patch_service_dependencies(monkeypatch)

    npc_service = NPCService(Settings(backend_dir=TEST_BACKEND_DIR))

    first_runtime = npc_service.agent_runtime
    second_runtime = npc_service.agent_runtime

    assert first_runtime is second_runtime
    assert len(FakePiClient.instances) == 1
    assert first_runtime.pi_client is FakePiClient.instances[0]
    assert npc_service.state_manager.generator.agent_runtime is None


def test_service_close_closes_cached_pi_client(monkeypatch):
    FakePiClient.instances = []
    FakePiClient.init_delay_seconds = 0
    FakeRuntime.instances = []
    patch_service_dependencies(monkeypatch)
    npc_service = NPCService(Settings(backend_dir=TEST_BACKEND_DIR))
    _runtime = npc_service.agent_runtime
    pi_client = FakePiClient.instances[0]

    npc_service.close()

    assert pi_client.closed is True
    assert pi_client.shutdown_called is True


def test_service_agent_runtime_is_singleton_under_concurrent_access(monkeypatch):
    FakePiClient.instances = []
    FakePiClient.init_delay_seconds = 0.02
    FakeRuntime.instances = []
    patch_service_dependencies(monkeypatch)
    npc_service = NPCService(Settings(backend_dir=TEST_BACKEND_DIR))
    workers = 8
    start = threading.Barrier(workers)

    def get_runtime():
        start.wait(timeout=5)
        return npc_service.agent_runtime

    with ThreadPoolExecutor(max_workers=workers) as executor:
        runtimes = list(executor.map(lambda _: get_runtime(), range(workers)))

    assert len({id(runtime) for runtime in runtimes}) == 1
    assert len(FakePiClient.instances) == 1
    assert len(FakeRuntime.instances) == 1


def test_service_close_is_idempotent_and_synchronized_with_runtime_creation(monkeypatch):
    FakePiClient.instances = []
    FakePiClient.init_delay_seconds = 0.02
    FakeRuntime.instances = []
    patch_service_dependencies(monkeypatch)
    npc_service = NPCService(Settings(backend_dir=TEST_BACKEND_DIR))
    workers = 8
    start = threading.Barrier(workers)

    def access_or_close(index):
        start.wait(timeout=5)
        if index % 2:
            npc_service.close()
            return None
        try:
            return npc_service.agent_runtime
        except PiRuntimeError:
            return "closed"

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(access_or_close, range(workers)))

    npc_service.close()

    runtimes = [result for result in results if result not in (None, "closed")]
    assert len({id(runtime) for runtime in runtimes}) <= 1
    assert len(FakePiClient.instances) <= 1
    assert all(client.closed for client in FakePiClient.instances)
    assert all(client.shutdown_called for client in FakePiClient.instances)


class ShutdownAwarePiClient:
    instances = []

    def __init__(self, settings):
        self.settings = settings
        self.shutdown_called = False
        self.generate_calls = 0
        ShutdownAwarePiClient.instances.append(self)

    def generate(self, prompt):
        if self.shutdown_called:
            raise PiRuntimeError("Pi RPC client is shut down")
        self.generate_calls += 1
        return '{"reply":"ok","emotion":"neutral"}'

    def shutdown(self):
        self.shutdown_called = True


def test_service_close_shuts_down_borrowed_runtime_client(monkeypatch):
    ShutdownAwarePiClient.instances = []
    patch_service_dependencies(monkeypatch)
    monkeypatch.setattr(service_module, "PiRpcClient", ShutdownAwarePiClient)
    monkeypatch.setattr(service_module, "NPCAgentRuntime", NPCAgentRuntime)
    npc_service = NPCService(Settings(backend_dir=TEST_BACKEND_DIR))
    runtime = npc_service.agent_runtime
    pi_client = ShutdownAwarePiClient.instances[0]

    npc_service.close()

    try:
        runtime.reply(
            npc={"name": "Sam"},
            message="hello",
            route={},
            evidence={"lore": [], "short_memory": [], "long_memory": []},
            emotion_hint={},
            relationship={},
        )
    except PiRuntimeError as exc:
        assert "shut down" in str(exc)
    else:
        raise AssertionError("Expected borrowed runtime to reject after service close")

    assert pi_client.shutdown_called is True
    assert pi_client.generate_calls == 0
