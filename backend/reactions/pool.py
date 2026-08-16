from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any


class PoolClosedError(RuntimeError):
    """Raised when a lease is requested from a permanently closed pool."""


class PiAgentPool:
    """A bounded pool of independently created Pi RPC clients.

    ``client_factory`` is called with no arguments the first time each slot is
    leased.  Clients are retained by their slot and reused after release.
    ``close`` permanently closes the pool and shuts down idle clients. Clients
    leased at close are shut down when their callers release them; callers must
    not use a client after close.
    """

    def __init__(self, size: int, client_factory: Callable[[], Any]) -> None:
        if size <= 0:
            raise ValueError("pool size must be positive")
        self._slots: list[Any | None] = [None] * size
        self._leased: set[int] = set()
        self._creating: set[int] = set()
        self._factory = client_factory
        self._closed = False
        self._condition = threading.Condition()

    @property
    def size(self) -> int:
        return len(self._slots)

    @property
    def available(self) -> int:
        with self._condition:
            if self._closed:
                return 0
            return len(self._slots) - len(self._leased) - len(self._creating)

    def acquire(self, timeout: float | None = None) -> Any | None:
        """Lease one client, waiting at most ``timeout`` for a free slot.

        Once a slot is reserved, lazy factory construction is allowed to
        finish even if the timeout elapses; construction runs outside the
        pool condition lock.
        """
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._condition:
            while True:
                if self._closed:
                    raise PoolClosedError("Pi agent pool is shut down")
                slot = self._free_slot()
                if slot is not None:
                    self._leased.add(slot)
                    if self._slots[slot] is not None:
                        return self._slots[slot]
                    self._creating.add(slot)
                    break

                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                else:
                    remaining = None
                self._condition.wait(remaining)

        try:
            client = self._factory()
        except Exception:
            with self._condition:
                self._creating.remove(slot)
                self._leased.remove(slot)
                self._condition.notify_all()
            raise

        with self._condition:
            self._creating.remove(slot)
            if self._closed:
                self._leased.remove(slot)
                self._slots[slot] = None
                self._condition.notify_all()
                should_shutdown = True
            else:
                self._slots[slot] = client
                self._condition.notify_all()
                should_shutdown = False
        if should_shutdown:
            self._shutdown_client(client)
            raise PoolClosedError("Pi agent pool is shut down")
        return client

    def try_acquire(self, timeout: float = 0) -> Any | None:
        """Return a client if one can be leased before ``timeout`` expires."""
        return self.acquire(timeout=timeout)

    def release(self, client: Any) -> None:
        """Return a client belonging to this pool exactly once."""
        should_shutdown = False
        with self._condition:
            for slot, owned in enumerate(self._slots):
                if owned is client:
                    if slot not in self._leased:
                        raise ValueError("client is not currently leased")
                    self._leased.remove(slot)
                    if self._closed:
                        self._slots[slot] = None
                        self._condition.notify_all()
                        should_shutdown = True
                    else:
                        should_shutdown = False
                    if should_shutdown:
                        break
                    self._condition.notify()
                    return
            if not should_shutdown:
                raise ValueError("client does not belong to this pool")
        self._shutdown_client(owned)

    def close(self) -> None:
        """Permanently close the pool and shut down all created clients."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            clients = [
                client
                for slot, client in enumerate(self._slots)
                if client is not None and slot not in self._leased
            ]
            for slot, client in enumerate(self._slots):
                if client is not None and slot not in self._leased:
                    self._slots[slot] = None
            self._condition.notify_all()

        for client in clients:
            self._shutdown_client(client)

    shutdown = close

    def _free_slot(self) -> int | None:
        for slot in range(len(self._slots)):
            if slot not in self._leased and slot not in self._creating:
                return slot
        return None

    @staticmethod
    def _shutdown_client(client: Any) -> None:
        shutdown = getattr(client, "shutdown", None)
        if shutdown is None:
            shutdown = getattr(client, "close", None)
        if shutdown is not None:
            try:
                shutdown()
            except Exception:
                pass

    def __enter__(self) -> "PiAgentPool":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
