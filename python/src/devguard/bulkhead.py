"""Concurrency limiting (bulkhead isolation).

A bulkhead caps how many calls run at once against one dependency so a slow
dependency cannot exhaust every thread or connection. Calls beyond the limit
wait up to ``max_wait`` seconds (0 = reject immediately) and then fail with
:class:`~devguard.errors.BulkheadFull`. Waiting is bounded by ``max_queue``
so rejected load is shed rather than queued without limit (backpressure).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from .errors import BulkheadFull, ConfigurationError
from .observability import EventBus, emit

__all__ = ["Bulkhead", "AsyncBulkhead"]

T = TypeVar("T")


def _validate(max_concurrent: int, max_queue: int, max_wait: float) -> None:
    if not isinstance(max_concurrent, int) or max_concurrent < 1:
        raise ConfigurationError("max_concurrent must be an integer >= 1")
    if not isinstance(max_queue, int) or max_queue < 0:
        raise ConfigurationError("max_queue must be an integer >= 0")
    if max_wait < 0:
        raise ConfigurationError("max_wait must be >= 0")


class Bulkhead:
    """Thread-safe bulkhead for synchronous code."""

    def __init__(
        self,
        max_concurrent: int,
        *,
        max_queue: int = 0,
        max_wait: float = 0.0,
        name: str = "bulkhead",
        events: EventBus | None = None,
    ) -> None:
        _validate(max_concurrent, max_queue, max_wait)
        self.name = name
        self.max_concurrent = max_concurrent
        self.max_queue = max_queue
        self.max_wait = max_wait
        self._events = events
        self._cond = threading.Condition()
        self._active = 0
        self._waiting = 0

    @property
    def active(self) -> int:
        return self._active

    def _reject(self) -> BulkheadFull:
        emit(self._events, "bulkhead.rejected", self.name)
        return BulkheadFull(self.name, self.max_concurrent)

    def call(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        with self._cond:
            if self._active >= self.max_concurrent:
                if self._waiting >= self.max_queue or self.max_wait == 0:
                    raise self._reject()
                self._waiting += 1
                try:
                    ok = self._cond.wait_for(
                        lambda: self._active < self.max_concurrent, timeout=self.max_wait
                    )
                finally:
                    self._waiting -= 1
                if not ok:
                    raise self._reject()
            self._active += 1
        try:
            return fn(*args, **kwargs)
        finally:
            with self._cond:
                self._active -= 1
                self._cond.notify()


class AsyncBulkhead:
    """Bulkhead for coroutines on a single event loop."""

    def __init__(
        self,
        max_concurrent: int,
        *,
        max_queue: int = 0,
        max_wait: float = 0.0,
        name: str = "bulkhead",
        events: EventBus | None = None,
    ) -> None:
        _validate(max_concurrent, max_queue, max_wait)
        self.name = name
        self.max_concurrent = max_concurrent
        self.max_queue = max_queue
        self.max_wait = max_wait
        self._events = events
        self._sem = asyncio.Semaphore(max_concurrent)
        self._active = 0
        self._waiting = 0

    @property
    def active(self) -> int:
        return self._active

    def _reject(self) -> BulkheadFull:
        emit(self._events, "bulkhead.rejected", self.name)
        return BulkheadFull(self.name, self.max_concurrent)

    async def acall(self, fn: Callable[..., Awaitable[T]], /, *args: Any, **kwargs: Any) -> T:
        if self._active >= self.max_concurrent:
            if self._waiting >= self.max_queue or self.max_wait == 0:
                raise self._reject()
            self._waiting += 1
            try:
                await asyncio.wait_for(self._sem.acquire(), timeout=self.max_wait)
            except asyncio.TimeoutError:
                raise self._reject() from None
            finally:
                self._waiting -= 1
        else:
            await self._sem.acquire()
        self._active += 1
        try:
            return await fn(*args, **kwargs)
        finally:
            self._active -= 1
            self._sem.release()
