import asyncio

import pytest
from conftest import Seq

from devguard import (
    ConfigurationError,
    DeadlineExceeded,
    EventBus,
    FakeClock,
    Retry,
    RetryError,
    RetryPolicy,
    deadline_scope,
    retry,
)


class Flaky:
    def __init__(self, failures: int, exc: type[BaseException] = ConnectionError) -> None:
        self.failures = failures
        self.calls = 0
        self.exc = exc

    def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc("boom")
        return "ok"


def make(clock: FakeClock, **kw) -> Retry:
    return Retry(RetryPolicy(**kw), clock=clock, random=Seq(1.0))


def test_success_after_failures(clock: FakeClock) -> None:
    fn = Flaky(2)
    assert make(clock, max_attempts=3, base_delay=0.1).call(fn) == "ok"
    assert fn.calls == 3
    assert clock.sleeps == [0.1, 0.2]


def test_exhaustion_raises_retry_error_with_cause(clock: FakeClock) -> None:
    fn = Flaky(10)
    with pytest.raises(RetryError) as info:
        make(clock, max_attempts=4).call(fn)
    assert info.value.attempts == 4
    assert isinstance(info.value.__cause__, ConnectionError)
    assert fn.calls == 4


def test_backoff_is_capped(clock: FakeClock) -> None:
    fn = Flaky(5)
    make(clock, max_attempts=6, base_delay=1, max_delay=3, multiplier=2).call(fn)
    assert clock.sleeps == [1, 2, 3, 3, 3]


def test_full_jitter_uses_random_source(clock: FakeClock) -> None:
    r = Retry(RetryPolicy(max_attempts=3, base_delay=1.0), clock=clock, random=Seq(0.25, 0.5))
    r.call(Flaky(2))
    assert clock.sleeps == [0.25, 1.0]


def test_no_jitter(clock: FakeClock) -> None:
    r = Retry(RetryPolicy(max_attempts=3, base_delay=1.0, jitter="none"), clock=clock, random=Seq(0.0))
    r.call(Flaky(2))
    assert clock.sleeps == [1.0, 2.0]


def test_non_retryable_propagates_unchanged(clock: FakeClock) -> None:
    fn = Flaky(5, exc=ValueError)
    with pytest.raises(ValueError):
        make(clock, retry_on=(ConnectionError,)).call(fn)
    assert fn.calls == 1


def test_give_up_on_overrides_retry_on(clock: FakeClock) -> None:
    fn = Flaky(5, exc=PermissionError)
    with pytest.raises(PermissionError):
        make(clock, retry_on=(OSError,), give_up_on=(PermissionError,)).call(fn)
    assert fn.calls == 1


def test_retry_if_predicate(clock: FakeClock) -> None:
    fn = Flaky(5)
    with pytest.raises(ConnectionError):
        make(clock, retry_if=lambda e: False).call(fn)
    assert fn.calls == 1


def test_keyboard_interrupt_never_retried(clock: FakeClock) -> None:
    fn = Flaky(5, exc=KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        make(clock, retry_on=(BaseException,)).call(fn)
    assert fn.calls == 1


def test_on_retry_metadata(clock: FakeClock) -> None:
    seen = []
    r = Retry(RetryPolicy(max_attempts=3, base_delay=0.5, jitter="none"), clock=clock, on_retry=seen.append)
    r.call(Flaky(2))
    assert [(a.attempt, a.delay, type(a.exception)) for a in seen] == [
        (1, 0.5, ConnectionError),
        (2, 1.0, ConnectionError),
    ]


def test_events_emitted(clock: FakeClock) -> None:
    bus = EventBus()
    got = []
    bus.subscribe("*", lambda e: got.append(e.type))
    Retry(RetryPolicy(max_attempts=3), clock=clock, events=bus, random=Seq(0)).call(Flaky(1))
    assert got == ["retry.attempt_failed", "retry.succeeded"]


def test_max_total_delay_stops_early(clock: FakeClock) -> None:
    fn = Flaky(10)
    with pytest.raises(RetryError):
        make(clock, max_attempts=10, base_delay=1, max_delay=100, max_total_delay=3.5).call(fn)
    assert sum(clock.sleeps) <= 3.5
    assert fn.calls == 3  # slept 1 + 2, next 4 would exceed


def test_respects_deadline_scope(clock: FakeClock) -> None:
    fn = Flaky(10)
    with deadline_scope(2.5, clock), pytest.raises(DeadlineExceeded):
        make(clock, max_attempts=10, base_delay=1, max_delay=100).call(fn)
    assert sum(clock.sleeps) <= 2.5


@pytest.mark.parametrize(
    "kw",
    [
        {"max_attempts": 0},
        {"max_attempts": 101},
        {"base_delay": -1},
        {"max_delay": 0.01, "base_delay": 1},
        {"multiplier": 0.5},
        {"jitter": "half"},
        {"max_total_delay": -1},
        {"max_attempts": 1.5},
    ],
)
def test_invalid_config(kw) -> None:
    with pytest.raises(ConfigurationError):
        RetryPolicy(**kw)


def test_bad_random_source_rejected(clock: FakeClock) -> None:
    r = Retry(RetryPolicy(max_attempts=2), clock=clock, random=lambda: 2.0)
    with pytest.raises(ConfigurationError):
        r.call(Flaky(1))


def test_large_attempt_backoff_does_not_overflow() -> None:
    p = RetryPolicy(max_attempts=100, base_delay=1, max_delay=5, multiplier=10)
    assert p.backoff_cap(99) == 5


def test_decorator_sync_and_kwargs(clock: FakeClock) -> None:
    calls = []

    @retry(max_attempts=2, clock=clock, random=Seq(0))
    def f(x, *, y):
        calls.append((x, y))
        if len(calls) == 1:
            raise ConnectionError
        return x + y

    assert f(1, y=2) == 3
    assert f.__name__ == "f"


async def test_async_success_after_failure(clock: FakeClock) -> None:
    n = 0

    async def f() -> int:
        nonlocal n
        n += 1
        if n < 3:
            raise ConnectionError
        return n

    assert await make(clock, max_attempts=3).acall(f) == 3
    assert len(clock.sleeps) == 2


async def test_async_decorator(clock: FakeClock) -> None:
    @Retry(RetryPolicy(max_attempts=2), clock=clock, random=Seq(0))
    async def f() -> int:
        return 7

    assert await f() == 7


async def test_async_cancellation_is_not_retried() -> None:
    started = asyncio.Event()
    calls = 0

    async def slow() -> None:
        nonlocal calls
        calls += 1
        started.set()
        await asyncio.sleep(10)

    r = Retry(RetryPolicy(max_attempts=5, retry_on=(BaseException,)))
    task = asyncio.create_task(r.acall(slow))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == 1


async def test_async_cancel_during_backoff_sleep() -> None:
    calls = 0

    async def fail() -> None:
        nonlocal calls
        calls += 1
        raise ConnectionError

    r = Retry(RetryPolicy(max_attempts=5, base_delay=10, max_delay=10, jitter="none"))
    task = asyncio.create_task(r.acall(fail))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == 1


def test_circuit_open_not_retried_by_default(clock: FakeClock) -> None:
    from devguard import CircuitOpenError

    calls = 0

    def f() -> None:
        nonlocal calls
        calls += 1
        raise CircuitOpenError("c", 1.0)

    with pytest.raises(CircuitOpenError):
        make(clock, max_attempts=5).call(f)
    assert calls == 1


# -- Retry-After and open circuits (production audit #3, #4) -------------------

from devguard import CircuitOpenError, RateLimitExceeded, parse_retry_after, retry_after_hint  # noqa: E402


def test_parse_retry_after_forms() -> None:
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after(" 0 ") == 0.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("soon") is None
    assert parse_retry_after("-5") is None
    now = 784111777.0  # Sun, 06 Nov 1994 08:49:37 GMT
    assert parse_retry_after("Sun, 06 Nov 1994 08:50:37 GMT", now=now) == 60.0
    assert parse_retry_after("Sun, 06 Nov 1994 08:48:37 GMT", now=now) == 0.0


def test_retry_after_hint_reads_numeric_attribute_only() -> None:
    assert retry_after_hint(RateLimitExceeded(2.5, 10)) == 2.5
    e = ValueError()
    e.retry_after = "3"  # type: ignore[attr-defined]
    assert retry_after_hint(e) is None
    e.retry_after = float("nan")  # type: ignore[attr-defined]
    assert retry_after_hint(e) is None
    assert retry_after_hint(ValueError()) is None


def test_retry_waits_at_least_retry_after(clock: FakeClock) -> None:
    calls = 0

    def limited() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RateLimitExceeded(retry_after=1.5, limit=10)
        return "ok"

    r = Retry(RetryPolicy(max_attempts=3, base_delay=0.1, max_delay=5), clock=clock, random=Seq(1.0))
    assert r.call(limited) == "ok"
    assert clock.sleeps == [1.5]  # hint 1.5s beats backoff 0.1s


def test_retry_after_beyond_max_delay_gives_up(clock: FakeClock) -> None:
    def limited() -> None:
        raise RateLimitExceeded(retry_after=60, limit=10)

    r = Retry(RetryPolicy(max_attempts=5, base_delay=0.1, max_delay=5), clock=clock, random=Seq(1.0))
    with pytest.raises(RetryError) as info:
        r.call(limited)
    assert info.value.attempts == 1 and clock.sleeps == []


def test_retry_after_can_be_disabled(clock: FakeClock) -> None:
    calls = 0

    def limited() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RateLimitExceeded(retry_after=60, limit=10)
        return "ok"

    r = Retry(
        RetryPolicy(max_attempts=2, base_delay=0.1, jitter="none", respect_retry_after=False), clock=clock
    )
    assert r.call(limited) == "ok"
    assert clock.sleeps == [0.1]


def test_custom_filters_do_not_reenable_open_circuit_retries(clock: FakeClock) -> None:
    calls = 0

    def open_circuit() -> None:
        nonlocal calls
        calls += 1
        raise CircuitOpenError("svc", 0.5)

    r = make(clock, max_attempts=5, give_up_on=(KeyError,), retry_if=lambda e: True)
    with pytest.raises(CircuitOpenError):
        r.call(open_circuit)
    assert calls == 1


def test_open_circuit_retry_is_opt_in_and_waits_retry_after(clock: FakeClock) -> None:
    calls = 0

    def flaky_circuit() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise CircuitOpenError("svc", 0.5)
        return "ok"

    r = Retry(RetryPolicy(max_attempts=2, base_delay=0.0, max_delay=1, retry_open_circuit=True), clock=clock)
    assert r.call(flaky_circuit) == "ok"
    assert clock.sleeps == [0.5]


def test_retry_if_evaluated_once_per_failure(clock: FakeClock) -> None:
    seen = []

    def predicate(exc: BaseException) -> bool:
        seen.append(exc)
        return False

    with pytest.raises(ConnectionError):
        make(clock, retry_if=predicate).call(Flaky(5))
    assert len(seen) == 1
