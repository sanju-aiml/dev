import asyncio
import threading

import pytest

from devguard import (
    AsyncSingleFlight,
    ConfigurationError,
    EventBus,
    FakeClock,
    IdempotencyConflict,
    IdempotencyGuard,
    MemoryIdempotencyStore,
    SingleFlight,
    fingerprint,
)
from devguard.errors import IdempotencyInProgress
from devguard.protection import validate_idempotency_key


def test_fingerprint_stable_and_distinct() -> None:
    a = fingerprint("post", "/pay", b'{"a":1}', scope="user-1")
    assert a == fingerprint("POST", "/pay", b'{"a":1}', scope="user-1")
    assert len(a) == 64
    assert a != fingerprint("POST", "/pay", b'{"a":1}', scope="user-2")
    assert a != fingerprint("POST", "/pay", b'{"a":2}', scope="user-1")
    assert fingerprint("GET", "/", None) != fingerprint("GET", "/", b"")
    # length prefixing prevents concatenation collisions
    assert fingerprint("GET", "/ab", "c") != fingerprint("GET", "/a", "bc")


def test_fingerprint_headers() -> None:
    h = {"Content-Type": "application/json", "X-Version": "2"}
    a = fingerprint("GET", "/", headers=h, include_headers=["x-version"])
    b = fingerprint("GET", "/", headers={"x-version": "3"}, include_headers=["X-Version"])
    assert a != b
    with pytest.raises(ConfigurationError):
        fingerprint("GET", "/", headers={"Authorization": "Bearer t"}, include_headers=["authorization"])


def test_fingerprint_hmac_differs() -> None:
    assert fingerprint("GET", "/", b"1") != fingerprint("GET", "/", b"1", secret=b"k")
    assert fingerprint("GET", "/", b"1", secret=b"k") == fingerprint("GET", "/", b"1", secret=b"k")


def test_single_flight_threads() -> None:
    sf: SingleFlight[int] = SingleFlight()
    calls = 0
    gate = threading.Event()
    started = threading.Event()

    def work() -> int:
        nonlocal calls
        calls += 1
        started.set()
        gate.wait(5)
        return 1

    out: list[int] = []
    leader = threading.Thread(target=lambda: out.append(sf.do("k", work)))
    leader.start()
    started.wait(5)
    followers = [threading.Thread(target=lambda: out.append(sf.do("k", work))) for _ in range(5)]
    for t in followers:
        t.start()
    call = sf._calls["k"]
    while len(call.done._cond._waiters) < 5:  # CPython detail: wait until all followers block
        threading.Event().wait(0.001)
    gate.set()
    leader.join()
    for t in followers:
        t.join()
    assert calls == 1
    assert out == [1] * 6
    assert sf.in_flight() == 0


def test_single_flight_error_shared() -> None:
    sf: SingleFlight[int] = SingleFlight()

    def bad() -> int:
        raise ValueError

    with pytest.raises(ValueError):
        sf.do("k", bad)
    assert sf.in_flight() == 0


async def test_async_single_flight() -> None:
    sf: AsyncSingleFlight[int] = AsyncSingleFlight()
    calls = 0

    async def work() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return 5

    assert await asyncio.gather(*(sf.do("k", work) for _ in range(10))) == [5] * 10
    assert calls == 1 and sf.in_flight() == 0


async def test_async_single_flight_follower_cancel_does_not_cancel_leader() -> None:
    sf: AsyncSingleFlight[int] = AsyncSingleFlight()

    async def work() -> int:
        await asyncio.sleep(0.02)
        return 1

    leader = asyncio.create_task(sf.do("k", work))
    await asyncio.sleep(0)
    follower = asyncio.create_task(sf.do("k", work))
    await asyncio.sleep(0)
    follower.cancel()
    assert await leader == 1


def test_idempotency_replay_conflict_and_ttl(clock: FakeClock) -> None:
    bus = EventBus()
    events = []
    bus.subscribe("*", lambda e: events.append(e.type))
    g = IdempotencyGuard(ttl=60, clock=clock, events=bus)
    calls = 0

    def charge() -> dict:
        nonlocal calls
        calls += 1
        return {"id": calls}

    fp = fingerprint("POST", "/charge", b"100")
    assert g.execute("key-1", fp, charge) == {"id": 1}
    assert g.execute("key-1", fp, charge) == {"id": 1}
    assert calls == 1
    with pytest.raises(IdempotencyConflict):
        g.execute("key-1", fingerprint("POST", "/charge", b"999"), charge)
    clock.advance(60)
    assert g.execute("key-1", fp, charge) == {"id": 2}
    assert "idempotency.replayed" in events and "idempotency.conflict" in events


def test_idempotency_failure_is_not_stored(clock: FakeClock) -> None:
    g = IdempotencyGuard(clock=clock)

    def bad() -> None:
        raise RuntimeError

    with pytest.raises(RuntimeError):
        g.execute("k", "fp", bad)
    assert g.execute("k", "fp", lambda: 1) == 1


def test_idempotency_in_progress(clock: FakeClock) -> None:
    g = IdempotencyGuard(clock=clock)

    def outer() -> int:
        with pytest.raises(IdempotencyInProgress):
            g.execute("k", "fp", lambda: 2)
        return 1

    assert g.execute("k", "fp", outer) == 1


async def test_idempotency_async(clock: FakeClock) -> None:
    g = IdempotencyGuard(clock=clock)

    async def op() -> str:
        return "done"

    assert await g.aexecute("k", "fp", op) == "done"
    assert await g.aexecute("k", "fp", op) == "done"

    async def bad() -> str:
        raise ValueError

    with pytest.raises(ValueError):
        await g.aexecute("k2", "fp", bad)
    assert await g.aexecute("k2", "fp", op) == "done"


def test_idempotency_concurrent_threads_execute_once(clock: FakeClock) -> None:
    g = IdempotencyGuard(clock=clock)
    calls = 0
    gate = threading.Event()
    outcomes = []
    lock = threading.Lock()

    def op() -> int:
        nonlocal calls
        calls += 1
        gate.wait(5)
        return 1

    def worker() -> None:
        try:
            r = g.execute("same", "fp", op)
        except IdempotencyInProgress:
            r = "busy"
        with lock:
            outcomes.append(r)

    ts = [threading.Thread(target=worker) for _ in range(10)]
    for t in ts:
        t.start()
    while calls == 0:
        pass
    for _ in range(1000):
        with lock:
            if len(outcomes) == 9:
                break
        threading.Event().wait(0.001)
    gate.set()
    for t in ts:
        t.join()
    assert calls == 1
    assert outcomes.count(1) == 1 and outcomes.count("busy") == 9


@pytest.mark.parametrize("bad", ["", "a b", "x" * 256, "naïve", "tab\t"])
def test_idempotency_key_validation(bad) -> None:
    with pytest.raises(ConfigurationError):
        validate_idempotency_key(bad)


def test_store_bounded(clock: FakeClock) -> None:
    store = MemoryIdempotencyStore(max_records=10)
    g = IdempotencyGuard(clock=clock, store=store)
    for i in range(100):
        g.execute(f"k{i}", "fp", lambda: 1)
    assert len(store) == 10
    with pytest.raises(ConfigurationError):
        MemoryIdempotencyStore(0)
    with pytest.raises(ConfigurationError):
        IdempotencyGuard(ttl=0)
