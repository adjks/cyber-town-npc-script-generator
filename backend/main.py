from __future__ import annotations

from contextlib import asynccontextmanager
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from openai import APIConnectionError, APIError

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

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
            active_service = app.state.service
            close = getattr(active_service, "close", None)
            if close is not None:
                close()

    app = FastAPI(title="Cyber Town Backend", lifespan=lifespan)
    app.state.service = service
    app.state.settings = Settings()

    def current_service():
        if app.state.service is None:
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
    def chat(request: ChatRequest):
        try:
            return current_service().chat(request)
        except PiRuntimeError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Pi runtime unavailable",
                    "message": "Local Pi runtime is unavailable.",
                },
            ) from exc
        except RuntimeError as exc:
            message = str(exc)
            if "langchain_openai" in message or "LLM" in message or "API key" in message:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "error": "LLM not configured",
                        "message": message,
                    },
                ) from exc
            raise
        except (APIConnectionError, APIError) as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "LLM connection failed",
                    "message": str(exc),
                },
            ) from exc

    return app


app = create_app()
