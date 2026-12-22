import asyncio

import pytest

from conftest import Seq
from devguard import (
    Cache,
    CircuitBreaker,
    CircuitOpenError,
    CircuitState,
    ConfigurationError,
    DeadlineExceeded,
    Fallback,
    FakeClock,
    Policy,
    RateLimitExceeded,
    Retry,
    RetryError,
    RetryPolicy,
    TokenBucket,
)
from devguard.bulkhead import AsyncBulkhead, Bulkhead


def flaky(fail_times: int):
    state = {"n": 0}

    def f(*a, **k):
        state["n"] += 1
        if state["n"] <= fail_times:
            raise ConnectionError
        return state["n"]

    return f, state


def test_retry_with_breaker_counts_each_attempt(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=3, clock=clock)
    p = Policy(retry=Retry(RetryPolicy(max_attempts=3), clock=clock, random=Seq(0)), circuit_breaker=cb)
    f, st = flaky(99)
    with pytest.raises(RetryError):
        p.call(f)
    assert st["n"] == 3 and cb.state is CircuitState.OPEN


def test_open_breaker_stops_retries(clock: FakeClock) -> None:
    cb = CircuitBreaker(failure_threshold=1, clock=clock)
    p = Policy(retry=Retry(RetryPolicy(max_attempts=5, retry_on=(ConnectionError,)), clock=clock,
                           random=Seq(0)), circuit_breaker=cb)
    f, st = flaky(99)
    with pytest.raises(CircuitOpenError):
        p.call(f)
    assert st["n"] == 1


def test_rate_limit_consumed_once_per_logical_call(clock: FakeClock) -> None:
    tb = TokenBucket(2, 0.001, clock=clock)
    p = Policy(retry=Retry(RetryPolicy(max_attempts=3), clock=clock, random=Seq(0)), rate_limiter=tb)
    f, _ = flaky(2)
    assert p.call(f) == 3
    p.call(lambda: 1)
    with pytest.raises(RateLimitExceeded):
        p.call(lambda: 1)


def test_rate_limit_key_function(clock: FakeClock) -> None:
    tb = TokenBucket(1, 0.001, clock=clock)
    p = Policy(rate_limiter=tb, rate_limit_key=lambda user: user)
    p.call(lambda user: 1, "a")
    p.call(lambda user: 1, "b")
    with pytest.raises(RateLimitExceeded):
        p.call(lambda user: 1, "a")


def test_cache_requires_key_function(clock: FakeClock) -> None:
    with pytest.raises(ConfigurationError):
        Policy(cache=Cache(clock=clock))


def test_cache_hit_skips_rate_limit_and_scopes_by_user(clock: FakeClock) -> None:
    tb = TokenBucket(2, 0.001, clock=clock)
    calls = []

    def profile(user: str) -> str:
        calls.append(user)
        return f"profile-of-{user}"

    p = Policy(cache=Cache(clock=clock), cache_key=lambda user: f"profile:{user}", rate_limiter=tb)
    assert p.call(profile, "alice") == "profile-of-alice"
    for _ in range(5):
        assert p.call(profile, "alice") == "profile-of-alice"
    assert p.call(profile, "bob") == "profile-of-bob"
    assert calls == ["alice", "bob"]


def test_fallback(clock: FakeClock) -> None:
    p = Policy(circuit_breaker=CircuitBreaker(failure_threshold=1, clock=clock),
               fallback=Fallback(lambda exc: f"fallback:{type(exc).__name__}"))
    f, _ = flaky(99)
    assert p.call(f) == "fallback:ConnectionError"
    assert p.call(f) == "fallback:CircuitOpenError"


def test_fallback_filter(clock: FakeClock) -> None:
    p = Policy(fallback=Fallback(lambda e: 0, on=(KeyError,)))
    f, _ = flaky(99)
    with pytest.raises(ConnectionError):
        p.call(f)


def test_sync_total_timeout_stops_retrying(clock: FakeClock) -> None:
    p = Policy(retry=Retry(RetryPolicy(max_attempts=50, base_delay=1, max_delay=1, jitter="none"),
                           clock=clock), timeout=3.5)
    f, st = flaky(99)
    with pytest.raises(DeadlineExceeded):
        p.call(f)
    assert st["n"] == 4


def test_sync_attempt_timeout_rejected() -> None:
    p = Policy(attempt_timeout=1)
    with pytest.raises(ConfigurationError):
        p.call(lambda: 1)


@pytest.mark.parametrize("kw", [{"timeout": 0}, {"attempt_timeout": -1},
                                {"timeout": 1, "attempt_timeout": 2}])
def test_invalid(kw) -> None:
    with pytest.raises(ConfigurationError):
        Policy(**kw)


def test_bulkhead_and_health(clock: FakeClock) -> None:
    p = Policy(bulkhead=Bulkhead(1), circuit_breaker=CircuitBreaker(clock=clock),
               cache=Cache(clock=clock), cache_key=lambda: "k")
    assert p.call(lambda: 1) == 1
    h = p.health()
    assert h["circuit"] == "closed" and h["cache"]["size"] == 1 and h["bulkhead_active"] == 0


async def test_async_full_stack(clock: FakeClock) -> None:
    calls = 0

    async def svc(user: str) -> str:
        nonlocal calls
        calls += 1
        if calls < 2:
            raise ConnectionError
        return user.upper()

    p = Policy(
        retry=Retry(RetryPolicy(max_attempts=3), clock=clock, random=Seq(0)),
        circuit_breaker=CircuitBreaker(clock=clock),
        rate_limiter=TokenBucket(10, 1, clock=clock),
        cache=Cache(clock=clock), cache_key=lambda u: f"svc:{u}",
        async_bulkhead=AsyncBulkhead(2), timeout=5, attempt_timeout=1,
    )
    assert await p.acall(svc, "ann") == "ANN"
    assert await p.acall(svc, "ann") == "ANN"
    assert calls == 2
    assert p.health()["bulkhead_active"] == 0


async def test_async_attempt_timeout_retried() -> None:
    n = 0

    async def sometimes_slow() -> str:
        nonlocal n
        n += 1
        if n == 1:
            await asyncio.sleep(1)
        return "fast"

    p = Policy(retry=Retry(RetryPolicy(max_attempts=2, base_delay=0, max_delay=0)), attempt_timeout=0.02)
    assert await p.acall(sometimes_slow) == "fast"


async def test_async_total_timeout() -> None:
    async def slow() -> None:
        await asyncio.sleep(1)

    p = Policy(timeout=0.02)
    with pytest.raises(DeadlineExceeded):
        await p.acall(slow)


async def test_async_fallback_and_cancel_passthrough() -> None:
    async def bad() -> None:
        raise ValueError

    p = Policy(fallback=Fallback(lambda e: "fb"))
    assert await p.acall(bad) == "fb"

    async def hang() -> None:
        await asyncio.sleep(10)

    t = asyncio.create_task(p.acall(hang))
    await asyncio.sleep(0)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
