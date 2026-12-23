"""Rate limiter core types and the in-memory store."""

from __future__ import annotations

import hashlib
import threading
from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar

from .._clock import SYSTEM_CLOCK, Clock
from ..errors import ConfigurationError, RateLimitExceeded, StorageError
from ..observability import EventBus, emit

__all__ = ["Decision", "RateLimitStore", "MemoryStore", "RateLimiter", "normalize_key"]

S = TypeVar("S")

_MAX_KEY_LEN = 128


def normalize_key(key: str) -> str:
    """Bound key length; long keys are replaced by their SHA-256 digest."""
    if not isinstance(key, str):
        raise ConfigurationError("rate limit keys must be strings")
    if len(key) > _MAX_KEY_LEN or not key.isprintable():
        return "sha256:" + hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()
    return key


@dataclass(frozen=True)
class Decision:
    """Result of a rate limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: float
    """Seconds until the request could succeed (0 when allowed)."""


class RateLimitStore(Protocol):
    """Storage for per-key limiter state.

    ``update`` must apply ``step`` atomically with respect to other updates of
    the same key.
    """

    def update(self, key: str, step: Callable[[Any | None], tuple[Any, Decision]]) -> Decision: ...


class MemoryStore:
    """Thread-safe bounded LRU store.

    When ``max_keys`` is reached, the least recently used key is evicted. An
    evicted key starts again with a full allowance, so ``max_keys`` should
    exceed the number of concurrently active keys.
    """

    def __init__(self, max_keys: int = 10_000) -> None:
        if max_keys < 1:
            raise ConfigurationError("max_keys must be >= 1")
        self.max_keys = max_keys
        self._data: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()
        self.evictions = 0

    def update(self, key: str, step: Callable[[Any | None], tuple[Any, Decision]]) -> Decision:
        with self._lock:
            state = self._data.get(key)
            new_state, decision = step(state)
            self._data[key] = new_state
            self._data.move_to_end(key)
            while len(self._data) > self.max_keys:
                self._data.popitem(last=False)
                self.evictions += 1
            return decision

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


class RateLimiter(ABC, Generic[S]):
    """Base class for in-memory-capable algorithms built from a pure ``_step``."""

    def __init__(
        self,
        *,
        limit: int,
        name: str,
        clock: Clock = SYSTEM_CLOCK,
        store: RateLimitStore | None = None,
        events: EventBus | None = None,
    ) -> None:
        if not isinstance(limit, int) or limit < 1:
            raise ConfigurationError("limit/capacity must be an integer >= 1")
        self.limit = limit
        self.name = name
        self._clock = clock
        self._store: RateLimitStore = store if store is not None else MemoryStore()
        self._events = events

    @abstractmethod
    def _step(self, state: S | None, now: float, cost: int) -> tuple[S, Decision]: ...

    def acquire(self, key: str = "default", cost: int = 1) -> Decision:
        """Try to consume ``cost`` units for ``key``. Never blocks."""
        if not isinstance(cost, int) or cost < 1:
            raise ConfigurationError("cost must be an integer >= 1")
        if cost > self.limit:
            raise ConfigurationError("cost exceeds the limiter's capacity and can never succeed")
        k = normalize_key(key)
        now = self._clock.monotonic()
        try:
            decision = self._store.update(k, lambda s: self._step(s, now, cost))
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError("rate limit store failed") from exc
        if not decision.allowed:
            emit(self._events, "ratelimit.rejected", self.name, retry_after=decision.retry_after)
        return decision

    def check(self, key: str = "default", cost: int = 1) -> Decision:
        """Like :meth:`acquire` but raises :class:`RateLimitExceeded` when denied."""
        decision = self.acquire(key, cost)
        if not decision.allowed:
            raise RateLimitExceeded(decision.retry_after, decision.limit)
        return decision

    def wait(self, key: str = "default", cost: int = 1, timeout: float | None = None) -> Decision:
        """Block until ``cost`` units are available or ``timeout`` seconds pass.

        Sleeps for the limiter's own ``retry_after`` between attempts. Raises
        :class:`RateLimitExceeded` without sleeping when the next wait would cross
        the timeout, so callers never wait longer than they asked for.
        """
        return wait_for_capacity(self, self._clock, key, cost, timeout)

    async def wait_async(self, key: str = "default", cost: int = 1, timeout: float | None = None) -> Decision:
        """Async :meth:`wait`; suspends the task instead of blocking the thread."""
        return await await_capacity(self, self._clock, key, cost, timeout)


class _Acquirer(Protocol):
    def acquire(self, key: str = ..., cost: int = ...) -> Decision: ...


def _validate_timeout(timeout: float | None) -> None:
    if timeout is not None and not timeout >= 0:
        raise ConfigurationError("timeout must be >= 0 or None")


def wait_for_capacity(
    limiter: _Acquirer, clock: Clock, key: str, cost: int, timeout: float | None
) -> Decision:
    """Shared blocking wait used by memory and Redis limiters."""
    _validate_timeout(timeout)
    deadline = None if timeout is None else clock.monotonic() + timeout
    while True:
        decision = limiter.acquire(key, cost)
        if decision.allowed:
            return decision
        if deadline is not None and clock.monotonic() + decision.retry_after > deadline:
            raise RateLimitExceeded(decision.retry_after, decision.limit)
        clock.sleep(decision.retry_after)


async def await_capacity(
    limiter: _Acquirer, clock: Clock, key: str, cost: int, timeout: float | None
) -> Decision:
    """Shared async wait used by memory and Redis limiters."""
    _validate_timeout(timeout)
    deadline = None if timeout is None else clock.monotonic() + timeout
    while True:
        decision = limiter.acquire(key, cost)
        if decision.allowed:
            return decision
        if deadline is not None and clock.monotonic() + decision.retry_after > deadline:
            raise RateLimitExceeded(decision.retry_after, decision.limit)
        await clock.asleep(decision.retry_after)
