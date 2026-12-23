"""Deadlines and timeouts.

* :class:`Deadline` is an absolute point in monotonic time. Deadlines nest:
  an inner scope can only shorten, never extend, the outer one.
* Async code is cancelled cooperatively via :func:`asyncio.wait_for`.
* Sync code **cannot be forcibly interrupted** in Python. :class:`ThreadTimeout`
  stops *waiting* for a worker thread when the timeout fires, but the thread
  keeps running until the function returns. Use it only for functions that
  are safe to abandon, and prefer cooperative checks via ``Deadline.check()``.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import contextvars
import math
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar

from ._clock import SYSTEM_CLOCK, Clock
from .errors import ConfigurationError, DeadlineExceeded

__all__ = [
    "Deadline",
    "deadline_scope",
    "current_deadline",
    "with_timeout",
    "ThreadTimeout",
]

T = TypeVar("T")

_current: contextvars.ContextVar[Deadline | None] = contextvars.ContextVar("devguard_deadline", default=None)


def _validate(seconds: float) -> float:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
        raise ConfigurationError("timeout must be a number of seconds")
    if math.isnan(seconds) or seconds <= 0:
        raise ConfigurationError("timeout must be > 0")
    return float(seconds)


@dataclass(frozen=True)
class Deadline:
    """An absolute monotonic deadline."""

    expires_at: float
    clock: Clock = SYSTEM_CLOCK

    @classmethod
    def after(cls, seconds: float, clock: Clock = SYSTEM_CLOCK) -> Deadline:
        return cls(clock.monotonic() + _validate(seconds), clock)

    def remaining(self) -> float:
        return max(0.0, self.expires_at - self.clock.monotonic())

    def expired(self) -> bool:
        return self.clock.monotonic() >= self.expires_at

    def check(self) -> None:
        """Raise :class:`DeadlineExceeded` if the deadline has passed."""
        if self.expired():
            raise DeadlineExceeded("deadline exceeded")

    def shorten(self, seconds: float) -> Deadline:
        """Return the earlier of this deadline and ``now + seconds``."""
        other = Deadline.after(seconds, self.clock)
        return self if self.expires_at <= other.expires_at else other


def current_deadline() -> Deadline | None:
    """Deadline of the innermost active :func:`deadline_scope`, if any."""
    return _current.get()


@contextlib.contextmanager
def deadline_scope(seconds: float, clock: Clock = SYSTEM_CLOCK) -> Iterator[Deadline]:
    """Set a deadline for the enclosed block (sync or async code).

    The scope does not interrupt anything by itself; components such as
    :class:`~devguard.retry.Retry` and :func:`with_timeout` honour it.
    """
    parent = _current.get()
    new = Deadline.after(seconds, clock)
    if parent is not None and parent.expires_at < new.expires_at:
        new = parent
    token = _current.set(new)
    try:
        yield new
    finally:
        _current.reset(token)


async def with_timeout(awaitable_fn: Callable[[], Awaitable[T]], seconds: float | None = None) -> T:
    """Run ``awaitable_fn()`` with a timeout, honouring the current deadline.

    On timeout the inner task is cancelled (its ``finally`` blocks run) and
    :class:`DeadlineExceeded` is raised. Exceptions raised by the operation itself,
    including its own ``TimeoutError``, propagate unchanged.
    """
    limit: float | None = _validate(seconds) if seconds is not None else None
    parent = current_deadline()
    if parent is not None:
        rem = parent.remaining()
        if rem <= 0:
            raise DeadlineExceeded("deadline exceeded before start")
        limit = rem if limit is None else min(limit, rem)
    if limit is None:
        return await awaitable_fn()
    task = asyncio.ensure_future(awaitable_fn())
    try:
        done, _ = await asyncio.wait({task}, timeout=limit)
    except BaseException:
        # The caller was cancelled: cancel the inner work too and let it clean up.
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        raise
    if task in done:
        # The operation's own exceptions (including its own TimeoutError) propagate unchanged.
        return task.result()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    raise DeadlineExceeded(f"operation timed out after {limit:.3f}s")


class ThreadTimeout:
    """Wait at most ``seconds`` for a sync function running in a worker thread.

    The worker is **not** killed on timeout; it runs to completion in the
    background and its result is discarded. ``max_workers`` bounds how many
    abandoned calls can pile up. Call :meth:`close` (or use as a context
    manager) to release the pool.
    """

    def __init__(self, max_workers: int = 8) -> None:
        if max_workers < 1:
            raise ConfigurationError("max_workers must be >= 1")
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="devguard-timeout"
        )

    def call(self, fn: Callable[..., T], seconds: float, /, *args: Any, **kwargs: Any) -> T:
        limit = _validate(seconds)
        parent = current_deadline()
        if parent is not None:
            limit = min(limit, parent.remaining())
            if limit <= 0:
                raise DeadlineExceeded("deadline exceeded before start")
        ctx = contextvars.copy_context()
        future = self._pool.submit(ctx.run, fn, *args, **kwargs)
        try:
            return future.result(timeout=limit)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()  # only effective if not yet started
            raise DeadlineExceeded(f"operation timed out after {limit:.3f}s") from exc

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> ThreadTimeout:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
