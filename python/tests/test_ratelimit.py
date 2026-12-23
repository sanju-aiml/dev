import threading

import pytest

from devguard import (
    ConfigurationError,
    EventBus,
    FakeClock,
    FixedWindow,
    LeakyBucket,
    MemoryStore,
    RateLimitExceeded,
    SlidingWindow,
    StorageError,
    TokenBucket,
)
from devguard.ratelimit import normalize_key


def test_token_bucket_burst_then_refill(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=5, refill_rate=1, clock=clock)
    assert all(tb.acquire().allowed for _ in range(5))
    d = tb.acquire()
    assert not d.allowed and d.retry_after == pytest.approx(1.0)
    clock.advance(0.999)
    assert not tb.acquire().allowed
    clock.advance(0.001)
    assert tb.acquire().allowed


def test_token_bucket_never_exceeds_capacity(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=3, refill_rate=10, clock=clock)
    tb.acquire()
    clock.advance(1000)
    assert tb.acquire().remaining == 2


def test_token_bucket_cost(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=10, refill_rate=2, clock=clock)
    assert tb.acquire(cost=8).remaining == 2
    d = tb.acquire(cost=4)
    assert not d.allowed and d.retry_after == pytest.approx(1.0)
    with pytest.raises(ConfigurationError):
        tb.acquire(cost=11)
    with pytest.raises(ConfigurationError):
        tb.acquire(cost=0)


def test_keys_are_independent(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=1, refill_rate=1, clock=clock)
    assert tb.acquire("a").allowed
    assert tb.acquire("b").allowed
    assert not tb.acquire("a").allowed


def test_leaky_bucket(clock: FakeClock) -> None:
    lb = LeakyBucket(capacity=3, leak_rate=1, clock=clock)
    assert [lb.acquire().allowed for _ in range(4)] == [True, True, True, False]
    clock.advance(1)
    assert lb.acquire().allowed
    assert not lb.acquire().allowed


def test_fixed_window_boundaries(clock: FakeClock) -> None:
    clock2 = FakeClock(start=10.0)
    fw = FixedWindow(limit=2, window=10, clock=clock2)
    assert fw.acquire().allowed and fw.acquire().allowed
    d = fw.acquire()
    assert not d.allowed and d.retry_after == pytest.approx(10.0)
    clock2.advance(9.999)
    assert not fw.acquire().allowed
    clock2.advance(0.001)
    assert fw.acquire().allowed


def test_sliding_window_exact(clock: FakeClock) -> None:
    sw = SlidingWindow(limit=3, window=10, clock=clock)
    sw.acquire()
    clock.advance(4)
    sw.acquire()
    sw.acquire()
    d = sw.acquire()
    assert not d.allowed and d.retry_after == pytest.approx(6.0)
    clock.advance(5.999)
    assert not sw.acquire().allowed
    clock.advance(0.001)
    assert sw.acquire().allowed
    assert not sw.acquire().allowed


def test_sliding_window_memory_bounded(clock: FakeClock) -> None:
    store = MemoryStore()
    sw = SlidingWindow(limit=5, window=1, clock=clock, store=store)
    for _ in range(1000):
        sw.acquire()
        clock.advance(0.01)
    state = store._data["default"]
    assert len(state) <= 5


def test_check_raises(clock: FakeClock) -> None:
    fw = FixedWindow(limit=1, window=1, clock=clock)
    fw.check()
    with pytest.raises(RateLimitExceeded) as info:
        fw.check()
    assert info.value.limit == 1


def test_store_bounded_lru(clock: FakeClock) -> None:
    store = MemoryStore(max_keys=100)
    tb = TokenBucket(1, 1, clock=clock, store=store)
    for i in range(1000):
        tb.acquire(f"user-{i}")
    assert len(store) == 100
    assert store.evictions == 900


def test_long_and_unprintable_keys_are_hashed() -> None:
    assert normalize_key("a" * 500).startswith("sha256:")
    assert normalize_key("bad\nkey").startswith("sha256:")
    assert normalize_key("ok") == "ok"
    with pytest.raises(ConfigurationError):
        normalize_key(123)  # type: ignore[arg-type]


def test_storage_failure_wrapped(clock: FakeClock) -> None:
    class Broken:
        def update(self, key, step):
            raise RuntimeError("disk on fire")

    tb = TokenBucket(1, 1, clock=clock, store=Broken())
    with pytest.raises(StorageError):
        tb.acquire()


def test_rejection_event(clock: FakeClock) -> None:
    bus = EventBus()
    got = []
    bus.subscribe("ratelimit.rejected", got.append)
    tb = TokenBucket(1, 1, clock=clock, events=bus)
    tb.acquire()
    tb.acquire()
    assert len(got) == 1


@pytest.mark.parametrize(
    "factory",
    [
        lambda: TokenBucket(0, 1),
        lambda: TokenBucket(1, 0),
        lambda: TokenBucket(1, float("inf")),
        lambda: LeakyBucket(1, -1),
        lambda: FixedWindow(1, 0),
        lambda: SlidingWindow(-1, 1),
        lambda: TokenBucket(1.5, 1),
        lambda: MemoryStore(0),
    ],
)
def test_invalid_config(factory) -> None:
    with pytest.raises(ConfigurationError):
        factory()


@pytest.mark.parametrize(
    "make",
    [
        lambda c: TokenBucket(100, 0.0001, clock=c),
        lambda c: LeakyBucket(100, 0.0001, clock=c),
        lambda c: FixedWindow(100, 1000, clock=c),
        lambda c: SlidingWindow(100, 1000, clock=c),
    ],
)
def test_exact_under_thread_contention(make, clock: FakeClock) -> None:
    limiter = make(clock)
    allowed = 0
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def worker() -> None:
        nonlocal allowed
        barrier.wait()
        for _ in range(50):
            if limiter.acquire().allowed:
                with lock:
                    allowed += 1

    ts = [threading.Thread(target=worker) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert allowed == 100


def test_clock_going_backwards_is_tolerated() -> None:
    class Jumpy(FakeClock):
        def set(self, v):
            self._now = v

    c = Jumpy(100)
    tb = TokenBucket(2, 1, clock=c)
    tb.acquire()
    c.set(50)
    d = tb.acquire()
    assert d.allowed and d.remaining == 0


# -- bounded waiting (production audit #5) ------------------------------------


def test_wait_sleeps_retry_after_then_acquires(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=1, refill_rate=2, clock=clock)
    tb.wait()
    d = tb.wait()
    assert d.allowed and clock.sleeps == [pytest.approx(0.5)]


def test_wait_without_timeout_blocks_until_allowed(clock: FakeClock) -> None:
    fw = FixedWindow(limit=1, window=10, clock=clock)
    fw.wait()
    assert fw.wait().allowed
    assert sum(clock.sleeps) == pytest.approx(10)


def test_wait_raises_instead_of_crossing_timeout(clock: FakeClock) -> None:
    fw = FixedWindow(limit=1, window=10, clock=clock)
    fw.wait()
    with pytest.raises(RateLimitExceeded) as info:
        fw.wait(timeout=5)
    assert info.value.retry_after == pytest.approx(10)
    assert clock.sleeps == []  # never slept past what the caller allowed
    assert fw.wait(timeout=10).allowed


@pytest.mark.parametrize("bad", [-1, float("nan")])
def test_wait_rejects_bad_timeout(clock: FakeClock, bad: float) -> None:
    with pytest.raises(ConfigurationError):
        TokenBucket(capacity=1, refill_rate=1, clock=clock).wait(timeout=bad)


async def test_wait_async(clock: FakeClock) -> None:
    tb = TokenBucket(capacity=1, refill_rate=4, clock=clock)
    await tb.wait_async()
    assert (await tb.wait_async(timeout=1)).allowed
    assert clock.sleeps == [pytest.approx(0.25)]
    with pytest.raises(RateLimitExceeded):
        await tb.wait_async(timeout=0.1)


async def test_wait_async_is_cancellable() -> None:
    import asyncio

    fw = FixedWindow(limit=1, window=60)
    fw.acquire()
    task = asyncio.ensure_future(fw.wait_async())
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
