import asyncio
import threading
import time

import pytest

from devguard import (
    ConfigurationError,
    Deadline,
    DeadlineExceeded,
    FakeClock,
    ThreadTimeout,
    current_deadline,
    deadline_scope,
    with_timeout,
)


def test_deadline_basics(clock: FakeClock) -> None:
    d = Deadline.after(5, clock)
    assert d.remaining() == 5 and not d.expired()
    clock.advance(5)
    assert d.expired() and d.remaining() == 0
    with pytest.raises(DeadlineExceeded):
        d.check()


def test_shorten(clock: FakeClock) -> None:
    d = Deadline.after(5, clock)
    assert d.shorten(10) is d
    assert d.shorten(1).remaining() == 1


def test_nested_scopes_only_shorten(clock: FakeClock) -> None:
    assert current_deadline() is None
    with deadline_scope(5, clock) as outer:
        with deadline_scope(100, clock) as inner:
            assert inner is outer
        with deadline_scope(1, clock) as inner2:
            assert inner2.remaining() == 1
        assert current_deadline() is outer
    assert current_deadline() is None


@pytest.mark.parametrize("bad", [0, -1, float("nan"), "1", True])
def test_invalid_timeouts(bad, clock: FakeClock) -> None:
    with pytest.raises(ConfigurationError):
        Deadline.after(bad, clock)


async def test_with_timeout_cancels_and_cleans_up() -> None:
    cleaned = asyncio.Event()

    async def slow() -> None:
        try:
            await asyncio.sleep(10)
        finally:
            cleaned.set()

    with pytest.raises(DeadlineExceeded):
        await with_timeout(slow, 0.02)
    assert cleaned.is_set()


async def test_with_timeout_passes_value_and_respects_scope() -> None:
    async def fast() -> int:
        return 3

    assert await with_timeout(fast, 1) == 3
    assert await with_timeout(fast) == 3

    async def slow() -> None:
        await asyncio.sleep(10)

    with deadline_scope(0.02):
        with pytest.raises(DeadlineExceeded):
            await with_timeout(slow, 5)


async def test_with_timeout_expired_scope_fails_fast(clock: FakeClock) -> None:
    async def never() -> None:
        raise AssertionError("must not run")

    with deadline_scope(1, clock):
        clock.advance(2)
        with pytest.raises(DeadlineExceeded):
            await with_timeout(never)


async def test_deadline_isolated_between_tasks() -> None:
    seen = []

    async def child() -> None:
        seen.append(current_deadline())

    with deadline_scope(5):
        t = asyncio.create_task(child())  # inherits context copy
    await t
    await child()
    assert seen[0] is not None and seen[1] is None


def test_thread_timeout() -> None:
    release = threading.Event()
    with ThreadTimeout(max_workers=2) as tt:
        assert tt.call(lambda x: x + 1, 1, 41) == 42
        with pytest.raises(DeadlineExceeded):
            tt.call(release.wait, 0.02, 5)
        release.set()


def test_thread_timeout_propagates_errors_and_deadline(clock: FakeClock) -> None:
    def bad() -> None:
        raise KeyError("x")

    with ThreadTimeout() as tt:
        with pytest.raises(KeyError):
            tt.call(bad, 1)
        with deadline_scope(1, clock):
            clock.advance(1)
            with pytest.raises(DeadlineExceeded):
                tt.call(time.sleep, 1, 0)
    with pytest.raises(ConfigurationError):
        ThreadTimeout(0)


async def test_with_timeout_passes_through_the_operations_own_timeout_error() -> None:
    # Regression: wait_for's TimeoutError and the operation's TimeoutError were indistinguishable,
    # so a driver's own socket timeout was reported as DeadlineExceeded.
    async def inner() -> None:
        raise TimeoutError("db socket timeout")

    with pytest.raises(TimeoutError, match="db socket timeout") as info:
        await with_timeout(inner, 5)
    assert not isinstance(info.value, DeadlineExceeded)


async def test_with_timeout_cancelling_the_caller_cancels_the_operation() -> None:
    started, cleaned = asyncio.Event(), asyncio.Event()

    async def inner() -> None:
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            cleaned.set()

    outer = asyncio.ensure_future(with_timeout(inner, 30))
    await started.wait()
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    assert cleaned.is_set()
