from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .models import EphemeralReaction


class EphemeralReactionStore:
    """Thread-safe in-memory storage for short-lived reaction results."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._items: dict[str, EphemeralReaction] = {}
        self._lock = threading.RLock()

    def _purge_expired(self) -> None:
        now = self._clock()
        expired = [key for key, item in self._items.items() if item.expires_at <= now]
        for key in expired:
            del self._items[key]

    def purge_expired(self) -> None:
        with self._lock:
            self._purge_expired()

    def put(self, reaction: EphemeralReaction) -> None:
        with self._lock:
            self._purge_expired()
            self._items[reaction.reaction_id] = reaction

    def get(self, reaction_id: str) -> EphemeralReaction | None:
        with self._lock:
            self._purge_expired()
            return self._items.get(reaction_id)

    def get_batch(self, reaction_batch_id: str) -> list[EphemeralReaction]:
        with self._lock:
            self._purge_expired()
            return [
                item
                for item in self._items.values()
                if item.reaction_batch_id == reaction_batch_id
            ]

    def delete(self, reaction_id: str) -> None:
        with self._lock:
            self._purge_expired()
            self._items.pop(reaction_id, None)
