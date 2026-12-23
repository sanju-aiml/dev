import asyncio
import threading

import pytest

from devguard import Cache, ConfigurationError, EventBus, FakeClock, make_key


def test_ttl_boundary(clock: FakeClock) -> None:
    c: Cache[int] = Cache(ttl=10, clock=clock)
    c.set("k", 1)
    clock.advance(9.999)
    assert c.get("k") == 1
    clock.advance(0.001)
    assert c.get("k") is None
    assert c.stats().expirations == 1


def test_lru_eviction(clock: FakeClock) -> None:
    bus = EventBus()
    ev = []
    bus.subscribe("cache.evicted", ev.append)
    c: Cache[int] = Cache(maxsize=2, clock=clock, events=bus)
    c.set("a", 1)
    c.set("b", 2)
    c.get("a")
    c.set("c", 3)
    assert "b" not in c and "a" in c and "c" in c
    assert c.stats().evictions == 1 and len(ev) == 1


def test_stats(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)
    c.get("x")
    c.set("x", 1)
    c.get("x")
    s = c.stats()
    assert (s.hits, s.misses, s.size) == (1, 1, 1)


def test_cached_none_is_distinguished(clock: FakeClock) -> None:
    c: Cache[None] = Cache(clock=clock)
    calls = 0

    def f() -> None:
        nonlocal calls
        calls += 1

    c.get_or_set("n", f)
    c.get_or_set("n", f)
    assert calls == 1


def test_invalidation(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)
    for k in ("user:1:a", "user:1:b", "user:2:a"):
        c.set(k, 1)
    assert c.invalidate_prefix("user:1:") == 2
    first_delete = c.delete("user:2:a")
    second_delete = c.delete("user:2:a")
    assert first_delete is True
    assert second_delete is False
    c.set("z", 1)
    c.clear()
    assert len(c) == 0


def test_purge_expired_and_per_entry_ttl(clock: FakeClock) -> None:
    c: Cache[int] = Cache(ttl=100, clock=clock)
    c.set("short", 1, ttl=1)
    c.set("long", 2)
    clock.advance(2)
    assert c.purge_expired() == 1
    assert c.get("long") == 2


def test_make_key_deterministic_and_typed() -> None:
    assert make_key("ns", 1, a={"x": 1, "y": 2}) == make_key("ns", 1, a={"y": 2, "x": 1})
    assert make_key("ns", 1) != make_key("ns", "1")
    assert make_key("ns", "a", "bc") != make_key("ns", "ab", "c")
    assert make_key("ns", "secret-value").startswith("ns:")
    assert "secret" not in make_key("ns", "secret-value")
    with pytest.raises(TypeError):
        make_key("ns", object())
    with pytest.raises(ValueError):
        make_key("ns", float("nan"))
    with pytest.raises(ConfigurationError):
        make_key("bad:ns")


def test_invalid_config(clock: FakeClock) -> None:
    with pytest.raises(ConfigurationError):
        Cache(maxsize=0)
    with pytest.raises(ConfigurationError):
        Cache(ttl=0)
    c: Cache[int] = Cache(clock=clock)
    with pytest.raises(ConfigurationError):
        c.set("k", 1, ttl=-1)
    with pytest.raises(ConfigurationError):
        c.set(1, 1)  # type: ignore[arg-type]


def test_get_or_set_single_flight_threads(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)
    calls = 0
    gate = threading.Event()
    barrier = threading.Barrier(10)

    def slow() -> int:
        nonlocal calls
        calls += 1
        gate.wait(5)
        return 42

    results = []

    def worker() -> None:
        barrier.wait()
        results.append(c.get_or_set("k", slow))

    ts = [threading.Thread(target=worker) for _ in range(10)]
    for t in ts:
        t.start()
    while calls == 0:
        pass
    gate.set()
    for t in ts:
        t.join()
    assert calls == 1 and results == [42] * 10
    assert c._key_locks == {}


def test_get_or_set_does_not_cache_exceptions(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)

    def bad() -> int:
        raise RuntimeError

    with pytest.raises(RuntimeError):
        c.get_or_set("k", bad)
    assert c.get_or_set("k", lambda: 5) == 5


async def test_aget_or_set_single_flight(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)
    calls = 0

    async def f() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return 7

    out = await asyncio.gather(*(c.aget_or_set("k", f) for _ in range(20)))
    assert out == [7] * 20 and calls == 1
    assert c._inflight == {}


async def test_aget_or_set_error_shared_then_retry(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)

    async def bad() -> int:
        await asyncio.sleep(0)
        raise ValueError("x")

    out = await asyncio.gather(*(c.aget_or_set("k", bad) for _ in range(5)), return_exceptions=True)
    assert all(isinstance(o, ValueError) for o in out)

    async def good() -> int:
        return 1

    assert await c.aget_or_set("k", good) == 1


async def test_aget_or_set_leader_cancel_lets_follower_retry(clock: FakeClock) -> None:
    c: Cache[int] = Cache(clock=clock)
    started = asyncio.Event()

    async def hang() -> int:
        started.set()
        await asyncio.sleep(10)
        return 0

    async def quick() -> int:
        return 9

    leader = asyncio.create_task(c.aget_or_set("k", hang))
    await started.wait()
    follower = asyncio.create_task(c.aget_or_set("k", quick))
    await asyncio.sleep(0)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    assert await follower == 9


def test_memory_stays_bounded(clock: FakeClock) -> None:
    c: Cache[bytes] = Cache(maxsize=50, clock=clock)
    for i in range(10_000):
        c.set(f"k{i}", b"x" * 100)
    assert len(c) == 50


# -- None as a value (production audit #12) -----------------------------------


def test_none_is_a_cached_value_distinguishable_from_a_miss(clock) -> None:
    from devguard import Cache

    c = Cache(maxsize=4, ttl=10, clock=clock)
    c.set("k", None)
    missing = object()
    assert c.get("k", missing) is None
    assert c.get("absent", missing) is missing
    assert "k" in c and "absent" not in c
    calls = []

    def factory() -> None:
        calls.append(1)

    assert c.get_or_set("n", factory) is None
    assert c.get_or_set("n", factory) is None
    assert calls == [1]  # a None result is cached, not recomputed
