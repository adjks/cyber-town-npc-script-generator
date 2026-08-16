from pathlib import Path
import sys

import pytest
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import Settings


CONFIG_ENV_VARS = (
    "LLM_MODEL_ID",
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "EMBEDDING_MODEL",
    "QDRANT_COLLECTION",
    "SHORT_MEMORY_LIMIT",
    "STATUS_REFRESH_SECONDS",
    "PI_ENABLED",
    "PI_COMMAND",
    "PI_TIMEOUT_SECONDS",
    "PI_MODEL",
    "PI_BASE_URL",
    "PI_API_KEY",
    "PI_AGENT_DIR",
    "MEMORY_PHASE2_ENABLED",
    "MEMORY_WORKER_MAX_JOBS",
    "MEMORY_WORKER_LEASE_SECONDS",
    "PI_REACTION_POOL_SIZE",
    "REACTION_QUEUE_MAX_SIZE",
    "REACTION_TASK_TIMEOUT_SECONDS",
    "REACTION_TTL_SECONDS",
    "REACTION_FALLBACK_ENABLED",
)


@pytest.fixture(autouse=True)
def clear_config_env(monkeypatch):
    for env_var in CONFIG_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)


def test_settings_plan_defaults(tmp_path: Path):
    settings = Settings(backend_dir=tmp_path)

    assert settings.llm_model_id == "gpt-4o-mini"
    assert settings.llm_api_key == ""
    assert settings.llm_base_url is None
    assert settings.embedding_model == "text-embedding-3-small"
    assert settings.qdrant_collection == "cyber_town_memories"
    assert settings.short_memory_limit == 10
    assert settings.status_refresh_seconds == 30
    assert settings.memory_phase2_enabled is False
    assert settings.memory_worker_max_jobs == 4
    assert settings.memory_worker_lease_seconds == 300
    assert settings.pi_reaction_pool_size == 4
    assert settings.reaction_queue_max_size == 32
    assert settings.reaction_task_timeout_seconds == 8
    assert settings.reaction_ttl_seconds == 6
    assert settings.reaction_fallback_enabled is True


def test_settings_reads_reaction_env_and_rejects_non_positive(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PI_REACTION_POOL_SIZE", "2")
    monkeypatch.setenv("REACTION_QUEUE_MAX_SIZE", "9")
    monkeypatch.setenv("REACTION_TASK_TIMEOUT_SECONDS", "3")
    monkeypatch.setenv("REACTION_TTL_SECONDS", "12")
    monkeypatch.setenv("REACTION_FALLBACK_ENABLED", "false")

    settings = Settings(backend_dir=tmp_path)

    assert settings.pi_reaction_pool_size == 2
    assert settings.reaction_queue_max_size == 9
    assert settings.reaction_task_timeout_seconds == 3
    assert settings.reaction_ttl_seconds == 12
    assert settings.reaction_fallback_enabled is False

    monkeypatch.setenv("REACTION_TTL_SECONDS", "0")
    with pytest.raises(ValueError, match="REACTION_TTL_SECONDS"):
        Settings(backend_dir=tmp_path)


def test_settings_defaults_to_local_pi_agent(tmp_path: Path):
    settings = Settings(backend_dir=tmp_path)

    assert settings.pi_enabled is True
    expected_command = tmp_path / "pi_agent" / "node_modules" / ".bin" / "pi"
    if sys.platform == "win32":
        expected_command = expected_command.with_suffix(".cmd")
    assert settings.pi_command == str(expected_command)
    assert settings.pi_timeout_seconds == 30
    assert settings.pi_model == "local-model-id"
    assert settings.pi_base_url == "http://127.0.0.1:11434/v1"
    assert settings.pi_api_key == "local"
    assert settings.pi_agent_dir == tmp_path / "pi_agent"


def test_settings_reads_pi_env_overrides(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PI_ENABLED", "false")
    monkeypatch.setenv("PI_COMMAND", "custom-pi")
    monkeypatch.setenv("PI_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("PI_MODEL", "custom-model")
    monkeypatch.setenv("PI_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("PI_API_KEY", "custom-key")

    settings = Settings(backend_dir=tmp_path)
    expected_command = tmp_path / "pi_agent" / "node_modules" / ".bin" / "custom-pi"
    if sys.platform == "win32":
        expected_command = expected_command.with_suffix(".cmd")

    assert settings.pi_enabled is False
    assert settings.pi_command == str(expected_command)
    assert settings.pi_timeout_seconds == 45
    assert settings.pi_model == "custom-model"
    assert settings.pi_base_url == "http://127.0.0.1:9999/v1"
    assert settings.pi_api_key == "custom-key"
    assert settings.pi_agent_dir == tmp_path / "pi_agent"


def test_settings_preserves_explicit_absolute_pi_command(tmp_path: Path):
    command = tmp_path / "tools" / "pi-wrapper"

    settings = Settings(backend_dir=tmp_path, pi_command=command)

    assert settings.pi_command == str(command)


def test_backend_env_example_pi_fields_parse_to_local_settings(monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1] / "backend"
    example = dotenv_values(backend_dir / ".env.example")
    env_example_text = (backend_dir / ".env.example").read_text(encoding="utf-8")
    for key, value in example.items():
        if value is not None:
            monkeypatch.setenv(key, value)

    settings = Settings(backend_dir=backend_dir)
    expected_command = backend_dir / "pi_agent" / "node_modules" / ".bin" / "pi"
    if sys.platform == "win32":
        expected_command = expected_command.with_suffix(".cmd")

    assert example["PI_AGENT_DIR"] == "pi_agent"
    assert example["MEMORY_PHASE2_ENABLED"] == "false"
    assert example["MEMORY_WORKER_MAX_JOBS"] == "4"
    assert example["MEMORY_WORKER_LEASE_SECONDS"] == "300"
    assert "Phase 2 记忆" in env_example_text
    assert settings.pi_agent_dir == backend_dir / "pi_agent"
    assert settings.pi_command == str(expected_command)
    assert settings.pi_base_url == "http://127.0.0.1:11434/v1"
    assert settings.memory_worker_lease_seconds == 300


def test_settings_reads_memory_worker_lease_env(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MEMORY_WORKER_LEASE_SECONDS", "120")

    settings = Settings(backend_dir=tmp_path)

    assert settings.memory_worker_lease_seconds == 120


def test_settings_rejects_pi_agent_dir_outside_local_project(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PI_AGENT_DIR", str(tmp_path.parent / "external-pi-agent"))

    with pytest.raises(ValueError, match="PI_AGENT_DIR"):
        Settings(backend_dir=tmp_path)


def test_settings_rejects_pi_agent_dir_that_escapes_backend(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PI_AGENT_DIR", "../external-pi-agent")

    with pytest.raises(ValueError, match="PI_AGENT_DIR"):
        Settings(backend_dir=tmp_path)


def test_settings_defaults_keep_storage_inside_backend(tmp_path: Path):
    settings = Settings(backend_dir=tmp_path)

    assert settings.data_path == tmp_path / "data.json"
    assert settings.storage_dir == tmp_path / "storage"
    assert settings.sqlite_path == tmp_path / "storage" / "town.db"
    assert settings.logs_dir == tmp_path / "storage" / "logs"
    assert settings.qdrant_path == tmp_path / "storage" / "qdrant"
    assert settings.qdrant_collection == "cyber_town_memories"


def test_settings_reads_model_env(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LLM_MODEL_ID", "test-model")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.test/v1")

    settings = Settings(backend_dir=tmp_path)

    assert settings.llm_model_id == "test-model"
    assert settings.llm_api_key == "test-key"
    assert settings.llm_base_url == "https://example.test/v1"


def test_settings_treats_empty_base_url_as_absent(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LLM_BASE_URL", "")

    settings = Settings(backend_dir=tmp_path)

    assert settings.llm_base_url is None


def test_settings_preserves_falsy_constructor_overrides(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("LLM_MODEL_ID", "env-model")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://env.test/v1")
    monkeypatch.setenv("EMBEDDING_MODEL", "env-embedding")
    monkeypatch.setenv("QDRANT_COLLECTION", "env_collection")
    monkeypatch.setenv("SHORT_MEMORY_LIMIT", "99")
    monkeypatch.setenv("STATUS_REFRESH_SECONDS", "99")

    settings = Settings(
        backend_dir=tmp_path,
        llm_model_id="",
        llm_api_key="",
        llm_base_url="",
        embedding_model="",
        qdrant_collection="",
        short_memory_limit=0,
        status_refresh_seconds=0,
    )

    assert settings.llm_model_id == ""
    assert settings.llm_api_key == ""
    assert settings.llm_base_url == ""
    assert settings.embedding_model == ""
    assert settings.qdrant_collection == ""
    assert settings.short_memory_limit == 0
    assert settings.status_refresh_seconds == 0


def test_reaction_stream_auth_defaults_fail_closed(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("REACTION_STREAM_SECRET", raising=False)
    settings = Settings(backend_dir=tmp_path)
    assert settings.reaction_stream_secret == ""
    assert settings.reaction_stream_token_ttl_seconds == 60


def test_reaction_stream_auth_reads_secret_and_ttl(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("REACTION_STREAM_SECRET", "review-secret")
    monkeypatch.setenv("REACTION_STREAM_TOKEN_TTL_SECONDS", "17")
    settings = Settings(backend_dir=tmp_path)
    assert settings.reaction_stream_secret == "review-secret"
    assert settings.reaction_stream_token_ttl_seconds == 17
