from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


def _default_backend_dir() -> Path:
    return Path(__file__).resolve().parent


def _env_or_default(name: str, default: str) -> str:
    return os.getenv(name) or default


def _env_or_none(name: str) -> Optional[str]:
    return os.getenv(name) or None


def _env_bool_or_default(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _positive_int_or_default(name: str, default: int) -> int:
    value = int(_env_or_default(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _positive_float_or_default(name: str, default: float) -> float:
    value = float(_env_or_default(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _resolve_pi_agent_dir(backend_dir: Path, value: Optional[Path | str]) -> Path:
    default_dir = backend_dir / "pi_agent"
    candidate = Path(value) if value else default_dir
    if not candidate.is_absolute():
        candidate = backend_dir / candidate

    resolved_default = default_dir.resolve()
    resolved_candidate = candidate.resolve()
    if (
        resolved_candidate != resolved_default
        and resolved_default not in resolved_candidate.parents
    ):
        raise ValueError(
            f"PI_AGENT_DIR must resolve inside {resolved_default}, got {resolved_candidate}"
        )
    return candidate


def _resolve_pi_command(pi_agent_dir: Path, value: Optional[Path | str]) -> str:
    command = Path(value) if value else Path("pi")
    if command.is_absolute():
        return str(command)

    if len(command.parts) == 1:
        command = pi_agent_dir / "node_modules" / ".bin" / command
    else:
        command = pi_agent_dir / command

    if os.name == "nt" and command.suffix == "":
        command = command.with_suffix(".cmd")
    return str(command)


@dataclass
class Settings:
    backend_dir: Path = field(default_factory=_default_backend_dir)
    llm_model_id: Optional[str] = None
    llm_api_key: Optional[str] = None
    llm_base_url: Optional[str] = None
    embedding_model: Optional[str] = None
    qdrant_collection: Optional[str] = None
    short_memory_limit: Optional[int] = None
    status_refresh_seconds: Optional[float] = None
    pi_enabled: Optional[bool] = None
    pi_command: Optional[str] = None
    pi_timeout_seconds: Optional[float] = None
    pi_model: Optional[str] = None
    pi_base_url: Optional[str] = None
    pi_api_key: Optional[str] = None
    pi_agent_dir: Optional[Path] = None
    memory_phase2_enabled: Optional[bool] = None
    memory_worker_max_jobs: Optional[int] = None
    memory_worker_lease_seconds: Optional[int] = None
    pi_reaction_pool_size: Optional[int] = None
    reaction_queue_max_size: Optional[int] = None
    reaction_queue_wait_timeout_seconds: Optional[float] = None
    reaction_task_timeout_seconds: Optional[int] = None
    reaction_ttl_seconds: Optional[int] = None
    reaction_fallback_enabled: Optional[bool] = None
    reaction_stream_secret: Optional[str] = None
    reaction_stream_token_ttl_seconds: Optional[int] = None
    reaction_client_api_key: Optional[str] = None

    def __post_init__(self) -> None:
        self.backend_dir = Path(self.backend_dir)
        load_dotenv(self.backend_dir / ".env")
        if self.llm_model_id is None:
            self.llm_model_id = _env_or_default("LLM_MODEL_ID", "gpt-4o-mini")
        if self.llm_api_key is None:
            self.llm_api_key = os.getenv("LLM_API_KEY", "")
        if self.llm_base_url is None:
            self.llm_base_url = _env_or_none("LLM_BASE_URL")
        if self.embedding_model is None:
            self.embedding_model = _env_or_default(
                "EMBEDDING_MODEL", "text-embedding-3-small"
            )
        if self.qdrant_collection is None:
            self.qdrant_collection = _env_or_default(
                "QDRANT_COLLECTION", "cyber_town_memories"
            )
        if self.short_memory_limit is None:
            self.short_memory_limit = int(_env_or_default("SHORT_MEMORY_LIMIT", "10"))
        if self.status_refresh_seconds is None:
            self.status_refresh_seconds = int(
                _env_or_default("STATUS_REFRESH_SECONDS", "30")
            )
        if self.pi_enabled is None:
            self.pi_enabled = _env_bool_or_default("PI_ENABLED", True)
        if self.pi_timeout_seconds is None:
            self.pi_timeout_seconds = int(_env_or_default("PI_TIMEOUT_SECONDS", "30"))
        if self.pi_model is None:
            self.pi_model = _env_or_default("PI_MODEL", "local-model-id")
        if self.pi_base_url is None:
            self.pi_base_url = _env_or_default(
                "PI_BASE_URL", "http://127.0.0.1:11434/v1"
            )
        if self.pi_api_key is None:
            self.pi_api_key = _env_or_default("PI_API_KEY", "local")
        if self.pi_agent_dir is None:
            self.pi_agent_dir = _resolve_pi_agent_dir(
                self.backend_dir, os.getenv("PI_AGENT_DIR")
            )
        else:
            self.pi_agent_dir = _resolve_pi_agent_dir(
                self.backend_dir, self.pi_agent_dir
            )
        if self.pi_command is None:
            self.pi_command = _resolve_pi_command(
                self.pi_agent_dir, os.getenv("PI_COMMAND")
            )
        else:
            self.pi_command = _resolve_pi_command(self.pi_agent_dir, self.pi_command)
        if self.memory_phase2_enabled is None:
            self.memory_phase2_enabled = _env_bool_or_default(
                "MEMORY_PHASE2_ENABLED", False
            )
        if self.memory_worker_max_jobs is None:
            self.memory_worker_max_jobs = int(
                _env_or_default("MEMORY_WORKER_MAX_JOBS", "4")
            )
        if self.memory_worker_lease_seconds is None:
            self.memory_worker_lease_seconds = int(
                _env_or_default("MEMORY_WORKER_LEASE_SECONDS", "300")
            )
        if self.pi_reaction_pool_size is None:
            self.pi_reaction_pool_size = _positive_int_or_default("PI_REACTION_POOL_SIZE", 4)
        elif self.pi_reaction_pool_size <= 0:
            raise ValueError("PI_REACTION_POOL_SIZE must be positive")
        if self.reaction_queue_max_size is None:
            self.reaction_queue_max_size = _positive_int_or_default("REACTION_QUEUE_MAX_SIZE", 32)
        elif self.reaction_queue_max_size <= 0:
            raise ValueError("REACTION_QUEUE_MAX_SIZE must be positive")
        if self.reaction_queue_wait_timeout_seconds is None:
            self.reaction_queue_wait_timeout_seconds = _positive_float_or_default(
                "REACTION_QUEUE_WAIT_TIMEOUT_SECONDS", 0.25
            )
        elif self.reaction_queue_wait_timeout_seconds <= 0:
            raise ValueError("REACTION_QUEUE_WAIT_TIMEOUT_SECONDS must be positive")
        if self.reaction_task_timeout_seconds is None:
            self.reaction_task_timeout_seconds = _positive_int_or_default(
                "REACTION_TASK_TIMEOUT_SECONDS", 8
            )
        elif self.reaction_task_timeout_seconds <= 0:
            raise ValueError("REACTION_TASK_TIMEOUT_SECONDS must be positive")
        if self.reaction_ttl_seconds is None:
            self.reaction_ttl_seconds = _positive_int_or_default("REACTION_TTL_SECONDS", 6)
        elif self.reaction_ttl_seconds <= 0:
            raise ValueError("REACTION_TTL_SECONDS must be positive")
        if self.reaction_fallback_enabled is None:
            self.reaction_fallback_enabled = _env_bool_or_default("REACTION_FALLBACK_ENABLED", True)
        if self.reaction_stream_secret is None:
            self.reaction_stream_secret = os.getenv("REACTION_STREAM_SECRET", "")
        if self.reaction_stream_token_ttl_seconds is None:
            self.reaction_stream_token_ttl_seconds = _positive_int_or_default("REACTION_STREAM_TOKEN_TTL_SECONDS", 60)
        if self.reaction_client_api_key is None:
            self.reaction_client_api_key = os.getenv("REACTION_CLIENT_API_KEY", "")

    @property
    def data_path(self) -> Path:
        return self.backend_dir / "data.json"

    @property
    def storage_dir(self) -> Path:
        return self.backend_dir / "storage"

    @property
    def sqlite_path(self) -> Path:
        return self.storage_dir / "town.db"

    @property
    def logs_dir(self) -> Path:
        return self.storage_dir / "logs"

    @property
    def qdrant_path(self) -> Path:
        return self.storage_dir / "qdrant"
