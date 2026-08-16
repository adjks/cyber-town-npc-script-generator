from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import sys
import threading
import hmac
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Header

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
    from backend.reactions.broker import ReactionBroker
except ImportError:
    from config import Settings
    from core.service import NPCService
    from models import ChatRequest
    from provider.pi_rpc import PiRuntimeError
    from reactions.broker import ReactionBroker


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
            close = getattr(active_service, "aclose", None)
            if close is not None:
                await close()
                return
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

    def reaction_auth_context():
        service = current_service()
        return service, getattr(service, "settings", app.state.settings)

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

    @app.websocket("/ws/reactions/{world_id}")
    async def reaction_socket(websocket: WebSocket, world_id: str, token: str | None = None):
        service, settings = reaction_auth_context()
        if not ReactionBroker.verify_world_token(settings.reaction_stream_secret, world_id, token):
            await websocket.close(code=1008)
            return
        broker = service.broker
        await broker.connect(world_id, websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await broker.disconnect(world_id, websocket)

    @app.get("/reaction-batches/{batch_id}")
    def get_reaction_batch(batch_id: str, world_id: str, token: str | None = None):
        service, settings = reaction_auth_context()
        if not ReactionBroker.verify_world_token(settings.reaction_stream_secret, world_id, token):
            raise HTTPException(status_code=403, detail="Invalid reaction token")
        get_batch = getattr(service, "get_existing_reaction_batch", None)
        batch = get_batch(batch_id) if get_batch else getattr(service, "reaction_batches", {}).get(batch_id)
        if batch is None or batch.world_id != world_id:
            raise HTTPException(status_code=404, detail="Reaction batch not found")
        get_store = getattr(service, "get_existing_reaction_store", None)
        store = get_store() if get_store else vars(service).get("reaction_store")
        reactions = store.get_batch(batch_id) if store is not None else []
        return {
            "batch": batch.model_dump(mode="json"),
            "reactions": [item.model_dump(mode="json") for item in reactions],
        }

    @app.post("/world-events/{event_id}/reactions", status_code=202)
    def trigger_reactions(event_id: str, world_id: str, background_tasks: BackgroundTasks, token: str | None = None):
        service, settings = reaction_auth_context()
        if not ReactionBroker.verify_world_token(settings.reaction_stream_secret, world_id, token):
            raise HTTPException(status_code=403, detail="Invalid reaction token")
        try:
            batch = service.trigger_reactions(event_id, world_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="World event not found")
        background_tasks.add_task(_run_reaction_batch_after_response, service, event_id, world_id)
        return {"batch": batch.model_dump(mode="json"), "status": batch.status}

    @app.post("/reaction-access/{world_id}")
    def reaction_access(world_id: str, x_reaction_client_key: str | None = Header(default=None)):
        service = current_service()
        service_settings = getattr(service, "settings", app.state.settings)
        configured_key = getattr(service_settings, "reaction_client_api_key", "") or ""
        if not configured_key:
            raise HTTPException(status_code=503, detail="Reaction access is not configured")
        if not x_reaction_client_key or not hmac.compare_digest(x_reaction_client_key, configured_key):
            raise HTTPException(status_code=403, detail="Invalid reaction client key")
        try:
            token = service.world_token(world_id)
        except (ValueError, AttributeError):
            raise HTTPException(status_code=503, detail="Reaction access is unavailable")
        try:
            token_expiry_text, signature = str(token).split(".", 1)
            if not signature:
                raise ValueError("malformed token")
            token_expiry = int(token_expiry_text)
            if not ReactionBroker.verify_world_token(
                service_settings.reaction_stream_secret,
                world_id,
                token,
                now=int(time.time()),
            ):
                raise ValueError("invalid issued token")
            expires_at = datetime.fromtimestamp(token_expiry, timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise HTTPException(status_code=503, detail="Reaction access is unavailable")
        return {"world_token": token, "expires_at": expires_at.isoformat()}

    return app


def _drain_memory_jobs_after_response(service) -> None:
    try:
        service.drain_memory_jobs()
    except Exception as exc:
        logger.warning(
            "Memory worker drain failed after chat response: error_type=%s",
            type(exc).__name__,
        )


def _run_reaction_batch_after_response(service, event_id: str, world_id: str) -> None:
    try:
        service.run_reaction_batch(event_id, world_id)
    except Exception:
        logger.exception("Reaction background task failed: event_id=%s", event_id)


app = create_app()
