from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import sys
import threading
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
logger = logging.getLogger(__name__)

try:
    from backend.config import Settings
    from backend.core.service import NPCService
    from backend.models import ChatRequest
    from backend.provider.pi_rpc import PiRuntimeError
except ImportError:
    from config import Settings
    from core.service import NPCService
    from models import ChatRequest
    from provider.pi_rpc import PiRuntimeError


def create_app(service=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            with app.state.service_lock:
                app.state.service_closed = True
                active_service = app.state.service
                app.state.service = None
            close = getattr(active_service, "close", None)
            if close is not None:
                close()

    app = FastAPI(title="Cyber Town Backend", lifespan=lifespan)
    app.state.service = service
    app.state.settings = Settings()
    app.state.service_lock = threading.RLock()
    app.state.service_closed = False

    def current_service():
        with app.state.service_lock:
            if app.state.service is None:
                if app.state.service_closed:
                    raise RuntimeError("NPC service is closed")
                app.state.service = NPCService(app.state.settings)
            return app.state.service

    @app.get("/health")
    def health():
        if app.state.service is None:
            return {"status": "ok"}
        return current_service().health()

    @app.get("/npcs")
    def list_npcs():
        return current_service().list_npcs()

    @app.get("/npcs/status")
    def get_statuses():
        return current_service().get_statuses()

    @app.get("/npcs/{npc_id}")
    def get_npc(npc_id: str):
        return current_service().get_npc(npc_id)

    @app.get("/npcs/{npc_id}/memories")
    def get_memories(npc_id: str, player_id: str = "player_001"):
        return current_service().get_memories(player_id, npc_id)

    @app.get("/npcs/{npc_id}/relationship")
    def get_relationship(npc_id: str, player_id: str = "player_001"):
        return current_service().get_relationship(player_id, npc_id)

    @app.post("/chat")
    def chat(request: ChatRequest, background_tasks: BackgroundTasks):
        try:
            service = current_service()
            response = service.chat(request)
            if service.settings.memory_phase2_enabled:
                background_tasks.add_task(_drain_memory_jobs_after_response, service)
            return response
        except PiRuntimeError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Pi runtime unavailable",
                    "message": "Local Pi runtime is unavailable.",
                },
            ) from exc

    return app


def _drain_memory_jobs_after_response(service) -> None:
    try:
        service.drain_memory_jobs()
    except Exception as exc:
        logger.warning(
            "Memory worker drain failed after chat response: error_type=%s",
            type(exc).__name__,
        )


app = create_app()
