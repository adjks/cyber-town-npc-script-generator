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
from backend.memory.phase2_models import MemoryAtom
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


class FakeMemoryStoreWithAtoms:
    def __init__(self):
        self.active_atoms = [
            MemoryAtom(
                memory_id="atom-1",
                world_id="P1",
                npc_id="SV001",
                memory_type="promise",
                content="Player will meet Shane tonight.",
                epistemic_status="experienced",
                source_event_id="evt-1",
                source_observation_id="obs-1",
                source_actor_id="player",
                subject_id="player",
                predicate="will_meet",
                object_id="Shane",
                confidence=0.8,
                importance=0.7,
                emotional_valence=0.1,
                visibility_scope="private_memory",
                created_at="2026-08-16T00:00:00+00:00",
                updated_at="2026-08-16T00:00:00+00:00",
            )
        ]
        self.legacy_records = [
            {
                "memory_id": "atom-1",
                "player_id": "P1",
                "npc_id": "SV001",
                "text": "Duplicated legacy copy.",
                "source": "dialogue",
                "emotion": "neutral",
                "created_at": "2026-08-15T00:00:00+00:00",
            },
            {
                "memory_id": "legacy-1",
                "player_id": "P1",
                "npc_id": "SV001",
                "text": "Legacy-only memory.",
                "source": "dialogue",
                "emotion": "neutral",
                "created_at": "2026-08-15T00:00:00+00:00",
            }
        ]

    def list_active_atoms(self, world_id, npc_id):
        assert (world_id, npc_id) == ("P1", "SV001")
        return self.active_atoms

    def list_long_memories(self, player_id, npc_id):
        assert (player_id, npc_id) == ("P1", "SV001")
        return self.legacy_records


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


def test_service_memories_prioritize_phase_two_atoms_when_enabled():
    npc_service = NPCService.__new__(NPCService)
    npc_service.settings = Settings(
        backend_dir=TEST_BACKEND_DIR, memory_phase2_enabled=True
    )
    npc_service.memory_store = FakeMemoryStoreWithAtoms()

    memories = npc_service.get_memories("P1", "SV001")

    assert [memory["memory_id"] for memory in memories] == ["atom-1", "legacy-1"]
    assert memories[0]["player_id"] == "P1"
    assert memories[0]["npc_id"] == "SV001"
    assert memories[0]["text"] == "Player will meet Shane tonight."
    assert memories[0]["source"] == "phase2_atom"
    assert memories[0]["record_kind"] == "atom"
    assert memories[0]["memory_type"] == "promise"
    assert memories[0]["epistemic_status"] == "experienced"
    assert memories[0]["source_event_id"] == "evt-1"
    assert memories[0]["source_observation_id"] == "obs-1"
    assert memories[0]["source_actor_id"] == "player"
    assert memories[0]["subject_id"] == "player"
    assert memories[0]["predicate"] == "will_meet"
    assert memories[0]["object_id"] == "Shane"
    assert memories[0]["confidence"] == 0.8
    assert memories[0]["importance"] == 0.7
    assert memories[0]["emotional_valence"] == 0.1
    assert memories[0]["visibility_scope"] == "private_memory"
    assert memories[0]["lifecycle_status"] == "active"
    assert memories[1]["record_kind"] == "legacy"


def test_service_world_token_uses_configured_ttl(monkeypatch):
    service = NPCService.__new__(NPCService)
    service.settings = Settings(
        backend_dir=TEST_BACKEND_DIR,
        reaction_stream_secret="review-secret",
        reaction_stream_token_ttl_seconds=10,
    )
    token = service.world_token("world-1", now=100)
    from backend.reactions.broker import ReactionBroker
    assert ReactionBroker.verify_world_token("review-secret", "world-1", token, now=109)
    assert not ReactionBroker.verify_world_token("review-secret", "world-1", token, now=110)
