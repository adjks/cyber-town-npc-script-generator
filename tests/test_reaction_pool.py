import threading
import time

import pytest

from backend.reactions.pool import PiAgentPool, PoolClosedError


class FakeClient:
    def __init__(self):
        self.shutdown_calls = 0

    def shutdown(self):
        self.shutdown_calls += 1


def test_pool_never_leases_more_than_configured_clients():
    pool = PiAgentPool(size=2, client_factory=FakeClient)

    assert pool.available == 2
    first, second = pool.acquire(), pool.acquire()
    assert first is not second
    assert pool.available == 0
    assert pool.try_acquire() is None
    pool.release(first)
    pool.release(second)
    assert pool.available == 2


def test_acquire_waits_until_release_or_timeout():
    pool = PiAgentPool(size=1, client_factory=FakeClient)
    client = pool.acquire()

    started = time.monotonic()
    assert pool.try_acquire(timeout=0.04) is None
    assert time.monotonic() - started >= 0.03

    pool.release(client)


def test_overlapping_acquires_are_bounded_by_size():
    pool = PiAgentPool(size=2, client_factory=FakeClient)
    barrier = threading.Barrier(3)
    active = 0
    peak = 0
    lock = threading.Lock()

    def worker():
        nonlocal active, peak
        client = pool.acquire(timeout=1)
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait()
        with lock:
            active -= 1
        pool.release(client)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait(timeout=1)
    assert peak == 2
    for thread in threads:
        thread.join(timeout=1)


def test_release_rejects_foreign_and_duplicate_clients():
    pool = PiAgentPool(size=1, client_factory=FakeClient)
    client = pool.acquire()
    with pytest.raises(ValueError):
        pool.release(FakeClient())
    pool.release(client)
    with pytest.raises(ValueError):
        pool.release(client)


def test_close_shuts_down_created_clients_and_blocks_new_leases():
    created = []

    def factory():
        client = FakeClient()
        created.append(client)
        return client

    pool = PiAgentPool(size=2, client_factory=factory)
    leased = pool.acquire()
    pool.close()
    pool.shutdown()

    assert len(created) == 1
    assert created[0].shutdown_calls == 0
    pool.release(leased)
    assert created[0].shutdown_calls == 1
    assert pool.available == 0
    with pytest.raises(PoolClosedError):
        pool.acquire(timeout=0)


def test_close_wakes_waiting_acquire():
    pool = PiAgentPool(size=1, client_factory=FakeClient)
    pool.acquire()
    result = []

    def waiter():
        try:
            pool.acquire(timeout=1)
        except PoolClosedError:
            result.append("closed")

    thread = threading.Thread(target=waiter)
    thread.start()
    time.sleep(0.03)
    pool.close()
    thread.join(timeout=1)
    assert result == ["closed"]


def test_close_does_not_shutdown_leased_client_until_release():
    pool = PiAgentPool(size=1, client_factory=FakeClient)
    client = pool.acquire()
    pool.close()
    assert client.shutdown_calls == 0
    pool.release(client)
    assert client.shutdown_calls == 1
    pool.close()
    assert client.shutdown_calls == 1


def test_factory_runs_without_holding_pool_condition():
    entered = threading.Event()
    unblock = threading.Event()

    def factory():
        entered.set()
        unblock.wait(timeout=1)
        return FakeClient()

    pool = PiAgentPool(size=1, client_factory=factory)
    errors = []

    def acquire():
        try:
            pool.acquire(timeout=1)
        except PoolClosedError:
            errors.append("closed")

    thread = threading.Thread(target=acquire)
    thread.start()
    assert entered.wait(timeout=1)
    pool.close()
    unblock.set()
    thread.join(timeout=1)
    assert not thread.is_alive()
    assert errors == ["closed"]


def test_factory_failure_releases_slot_for_retry():
    attempts = 0

    def factory():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("start failed")
        return FakeClient()

    pool = PiAgentPool(size=1, client_factory=factory)
    with pytest.raises(RuntimeError):
        pool.acquire()
    client = pool.acquire()
    assert attempts == 2
    pool.release(client)


def test_close_during_creation_shuts_down_created_client():
    entered = threading.Event()
    unblock = threading.Event()
    created = []

    def factory():
        entered.set()
        unblock.wait(timeout=1)
        client = FakeClient()
        created.append(client)
        return client

    pool = PiAgentPool(size=1, client_factory=factory)
    errors = []

    def acquire():
        try:
            pool.acquire(timeout=1)
        except PoolClosedError:
            errors.append("closed")

    thread = threading.Thread(target=acquire)
    thread.start()
    assert entered.wait(timeout=1)
    pool.close()
    unblock.set()
    thread.join(timeout=1)
    assert errors == ["closed"]
    assert created[0].shutdown_calls == 1
