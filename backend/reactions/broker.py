from __future__ import annotations

import asyncio
import logging
import hashlib
import hmac
from typing import Any, Literal

from fastapi import WebSocket
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator
from .models import EphemeralReaction, ReactionBatch

logger = logging.getLogger(__name__)


class ReactionEvent(BaseModel):
    """Public, deliberately small wire schema for reaction stream messages."""

    model_config = ConfigDict(extra="forbid")
    type: Literal[
        "reaction.batch.started", "reaction.ready", "reaction.fallback", "reaction.batch.completed"
    ]
    world_id: str
    reaction_batch_id: str
    batch: ReactionBatch | None = None
    reaction: EphemeralReaction | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> "ReactionEvent":
        if self.type in {"reaction.batch.started", "reaction.batch.completed"}:
            if self.batch is None or self.reaction is not None:
                raise ValueError("batch events require only batch payload")
            expected_status = "running" if self.type.endswith("started") else "completed"
            if self.batch.status != expected_status:
                raise ValueError("batch status does not match event type")
            if self.batch.world_id != self.world_id or self.batch.reaction_batch_id != self.reaction_batch_id:
                raise ValueError("batch identity does not match event")
        else:
            if self.reaction is None or self.batch is not None:
                raise ValueError("reaction events require only reaction payload")
            expected = "fallback" if self.type == "reaction.fallback" else "pi"
            if self.reaction.origin != expected:
                raise ValueError("reaction origin does not match event type")
            if self.reaction.reaction_batch_id != self.reaction_batch_id:
                raise ValueError("reaction batch does not match event")
        return self


class ReactionBroker:
    """Manage WebSockets by world and safely bridge worker threads to asyncio."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    @staticmethod
    def world_token(secret: str, world_id: str) -> str:
        return hmac.new(secret.encode(), world_id.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def verify_world_token(secret: str, world_id: str, token: str | None) -> bool:
        if not token:
            return False
        return hmac.compare_digest(ReactionBroker.world_token(secret, world_id), token)

    async def connect(self, world_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._loop = asyncio.get_running_loop()
            self._connections.setdefault(world_id, set()).add(websocket)

    async def disconnect(self, world_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            peers = self._connections.get(world_id)
            if peers is None:
                return
            peers.discard(websocket)
            if not peers:
                self._connections.pop(world_id, None)

    async def broadcast(self, world_id: str, event: ReactionEvent | dict[str, Any]) -> None:
        if validated_world := getattr(event, "world_id", None):
            if validated_world != world_id:
                logger.warning("Dropped reaction event for wrong world")
                return
        try:
            validated = event if isinstance(event, ReactionEvent) else ReactionEvent.model_validate(event)
        except (ValidationError, TypeError, ValueError):
            logger.warning("Dropped invalid reaction event")
            return
        if validated.world_id is not None and validated.world_id != world_id:
            logger.warning("Dropped reaction event for wrong world")
            return
        payload = validated.model_dump(mode="json", exclude_none=True)
        async with self._lock:
            peers = list(self._connections.get(world_id, ()))
        failed: list[WebSocket] = []
        for websocket in peers:
            try:
                await websocket.send_json(payload)
            except Exception:
                failed.append(websocket)
        if failed:
            async with self._lock:
                peers = self._connections.get(world_id)
                if peers is not None:
                    peers.difference_update(failed)
                    if not peers:
                        self._connections.pop(world_id, None)

    def broadcast_from_thread(self, world_id: str, event: ReactionEvent | dict[str, Any]) -> None:
        """Schedule a broadcast from synchronous orchestrator workers."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.broadcast(world_id, event), loop)
        except RuntimeError:
            logger.debug("Reaction event dropped because websocket loop is closed")

    async def close(self) -> None:
        async with self._lock:
            self._connections.clear()
            self._loop = None
