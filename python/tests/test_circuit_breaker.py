import asyncio
import threading

import pytest

from devguard import CircuitBreaker, CircuitOpenError, CircuitState, ConfigurationError, EventBus, FakeClock


def boom() -> None:
    raise ConnectionError("down")


def ok() -> str:
    return "ok"


def trip(cb: CircuitBreaker, n: int) -> None:
    for _ in range(n):
        with pytest.raises(ConnectionError):
            cb.call(boom)


def test_opens_after_threshold(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=3, recovery_timeout=10, clock=clock)
    trip(cb, 2)
    assert cb.state is CircuitState.CLOSED
    trip(cb, 1)
    assert cb.state is CircuitState.OPEN
    with pytest.raises(CircuitOpenError) as info:
        cb.call(ok)
    assert info.value.retry_after == pytest.approx(10)


def test_success_resets_consecutive_failures(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=3, clock=clock)
    trip(cb, 2)
    cb.call(ok)
    trip(cb, 2)
    assert cb.state is CircuitState.CLOSED


def test_recovery_to_half_open_then_closed(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=5, clock=clock)
    trip(cb, 1)
    clock.advance(4.999)
    assert cb.state is CircuitState.OPEN
    clock.advance(0.001)
    assert cb.state is CircuitState.HALF_OPEN
    assert cb.call(ok) == "ok"
    assert cb.state is CircuitState.CLOSED


def test_half_open_failure_reopens(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=5, clock=clock)
    trip(cb, 1)
    clock.advance(5)
    trip(cb, 1)
    assert cb.state is CircuitState.OPEN
    assert cb.snapshot().opened_at == clock.monotonic()


def test_success_threshold(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, success_threshold=3, clock=clock)
    trip(cb, 1)
    clock.advance(1)
    cb.call(ok)
    cb.call(ok)
    assert cb.state is CircuitState.HALF_OPEN
    cb.call(ok)
    assert cb.state is CircuitState.CLOSED


def test_ignored_exceptions_do_not_count(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, ignore=(KeyError,), clock=clock)

    def missing() -> None:
        raise KeyError("x")

    for _ in range(5):
        with pytest.raises(KeyError):
            cb.call(missing)
    assert cb.state is CircuitState.CLOSED


def test_failure_on_filter(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, failure_on=(TimeoutError,), clock=clock)
    trip(cb, 3)
    assert cb.state is CircuitState.CLOSED


def test_single_probe_under_threads(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock)
    trip(cb, 1)
    clock.advance(1)
    gate = threading.Event()
    entered = threading.Event()
    results: list[str] = []
    lock = threading.Lock()

    def probe() -> str:
        entered.set()
        gate.wait(5)
        return "probe"

    def worker() -> None:
        try:
            r = cb.call(probe)
        except CircuitOpenError:
            r = "rejected"
        with lock:
            results.append(r)

    first = threading.Thread(target=worker)
    first.start()
    assert entered.wait(5)
    others = [threading.Thread(target=worker) for _ in range(20)]
    for t in others:
        t.start()
    for t in others:
        t.join()
    gate.set()
    first.join()
    assert results.count("probe") == 1
    assert results.count("rejected") == 20
    assert cb.state is CircuitState.CLOSED


async def test_single_probe_async(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock)
    trip(cb, 1)
    clock.advance(1)
    release = asyncio.Event()

    async def probe() -> str:
        await release.wait()
        return "probe"

    first = asyncio.create_task(cb.acall(probe))
    await asyncio.sleep(0)
    rest = [asyncio.create_task(cb.acall(probe)) for _ in range(10)]
    outcomes = await asyncio.gather(*rest, return_exceptions=True)
    assert all(isinstance(o, CircuitOpenError) for o in outcomes)
    release.set()
    assert await first == "probe"
    assert cb.state is CircuitState.CLOSED


async def test_cancelled_probe_releases_slot(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock)
    trip(cb, 1)
    clock.advance(1)

    async def hang() -> None:
        await asyncio.sleep(10)

    task = asyncio.create_task(cb.acall(hang))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cb.state is CircuitState.HALF_OPEN
    assert cb.snapshot().half_open_in_flight == 0

    async def good() -> str:
        return "ok"

    assert await cb.acall(good) == "ok"


def test_concurrent_failures_open_exactly_once(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=50, clock=clock)
    transitions = []
    cb.on_state_change(lambda old, new: transitions.append((old, new)))
    barrier = threading.Barrier(16)

    def worker() -> None:
        barrier.wait()
        for _ in range(20):
            try:
                cb.call(boom)
            except (ConnectionError, CircuitOpenError):
                continue  # both outcomes are expected while the breaker trips

    ts = [threading.Thread(target=worker) for _ in range(16)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert transitions == [(CircuitState.CLOSED, CircuitState.OPEN)]


def test_listener_failure_isolated_and_events(clock: FakeClock) -> None:
    bus = EventBus()
    seen = []
    bus.subscribe("circuit.state_changed", lambda e: seen.append(dict(e.attributes)))
    cb = CircuitBreaker(failure_threshold=1, clock=clock, events=bus)
    cb.on_state_change(lambda o, n: 1 / 0)
    trip(cb, 1)
    assert seen == [{"old": "closed", "new": "open"}]
    assert cb.listener_errors == 1


def test_reset_and_force_open(clock: FakeClock) -> None:
    cb = CircuitBreaker(clock=clock)
    cb.force_open()
    assert cb.state is CircuitState.OPEN
    cb.reset()
    assert cb.state is CircuitState.CLOSED


def test_remove_listener(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, clock=clock)
    calls = []
    remove = cb.on_state_change(lambda o, n: calls.append(n))
    remove()
    trip(cb, 1)
    assert calls == []


def test_decorators(clock: FakeClock) -> None:
    cb = CircuitBreaker(clock=clock)

    @cb
    def f(x: int) -> int:
        return x * 2

    assert f(2) == 4


async def test_async_decorator(clock: FakeClock) -> None:
    cb = CircuitBreaker(clock=clock)

    @cb
    async def f() -> int:
        return 1

    assert await f() == 1


@pytest.mark.parametrize(
    "kw",
    [{"failure_threshold": 0}, {"recovery_timeout": 0}, {"success_threshold": 0}, {"half_open_max_calls": 0}],
)
def test_invalid_config(kw) -> None:
    with pytest.raises(ConfigurationError):
        CircuitBreaker(**kw)


def test_state_change_events_without_listeners(clock: FakeClock) -> None:
    bus = EventBus()
    seen = []
    bus.subscribe("circuit.state_changed", lambda e: seen.append(e.attributes["new"]))
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock, events=bus)
    trip(cb, 1)
    clock.advance(1)
    cb.call(ok)
    assert seen == ["open", "half_open", "closed"]


# -- regression: stale in-flight results (production audit #1) -----------------


def test_stale_failure_does_not_count_after_recovery(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout=1, clock=clock)
    stale = cb._acquire()  # a slow call admitted while CLOSED
    trip(cb, 2)  # breaker opens meanwhile
    clock.advance(1)
    cb.call(ok)  # probe succeeds: CLOSED again (new generation)
    assert cb.state is CircuitState.CLOSED
    cb._record(stale, ConnectionError("late"))  # the slow call finally fails
    assert cb.snapshot().consecutive_failures == 0
    trip(cb, 1)
    assert cb.state is CircuitState.CLOSED  # one fresh failure, not two


def test_stale_success_does_not_reset_new_failure_streak(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout=1, clock=clock)
    stale = cb._acquire()
    trip(cb, 2)
    clock.advance(1)
    cb.call(ok)
    trip(cb, 1)  # fresh failure in the new CLOSED period
    cb._record(stale, None)  # stale success must not wipe it
    assert cb.snapshot().consecutive_failures == 1
    trip(cb, 1)
    assert cb.state is CircuitState.OPEN


def test_stale_probe_cannot_close_after_force_open(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock)
    trip(cb, 1)
    clock.advance(1)
    probe = cb._acquire()
    assert probe[0] is True
    cb.force_open()  # operator re-opens while the probe is in flight
    cb._record(probe, None)
    assert cb.state is CircuitState.OPEN


def test_reset_discards_in_flight_results(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, clock=clock)
    stale = cb._acquire()
    cb.reset()
    cb._record(stale, ConnectionError())
    assert cb.state is CircuitState.CLOSED


async def test_stale_async_call_ignored_end_to_end(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, recovery_timeout=1, clock=clock)
    gate = asyncio.Event()

    async def slow_fail() -> None:
        await gate.wait()
        raise ConnectionError("late")

    slow = asyncio.create_task(cb.acall(slow_fail))
    await asyncio.sleep(0)
    trip(cb, 1)
    clock.advance(1)
    await cb.acall(asyncio.sleep, 0)  # probe succeeds -> CLOSED
    gate.set()
    with pytest.raises(ConnectionError):
        await slow
    assert cb.state is CircuitState.CLOSED
