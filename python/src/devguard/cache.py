"""Bounded TTL + LRU cache with stampede protection.

Keys are strings. Use :func:`make_key` to build deterministic keys from
structured parts; it hashes the canonical JSON form so values never appear in
the key itself. **Include every input that changes the response** (user,
tenant, permissions, locale) in the key; DevGuard cannot know which request
attributes affect authorization.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from ._clock import SYSTEM_CLOCK, Clock
from .errors import ConfigurationError
from .observability import EventBus, emit

__all__ = ["Cache", "CacheStats", "make_key"]

V = TypeVar("V")

_MISSING: Any = object()


def make_key(namespace: str, *parts: Any, **named: Any) -> str:
    """Deterministic key ``"<namespace>:<sha256>"`` from JSON-serializable parts.

    Dict ordering does not matter; types are preserved (``1`` != ``"1"``).
    Raises :class:`TypeError` for values JSON cannot represent, rather than
    falling back to ``repr`` (which can be non-deterministic).
    """
    if not namespace or ":" in namespace or not namespace.isprintable():
        raise ConfigurationError("namespace must be non-empty, printable, without ':'")
    payload = json.dumps(
        {"p": list(parts), "n": named},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return f"{namespace}:{hashlib.sha256(payload.encode()).hexdigest()}"


@dataclass(frozen=True)
class CacheStats:
    hits: int
    misses: int
    evictions: int
    expirations: int
    size: int
    maxsize: int


@dataclass
class _Entry(Generic[V]):
    value: V
    expires_at: float


class Cache(Generic[V]):
    """Thread-safe TTL/LRU cache.

    * ``maxsize`` bounds the number of entries (LRU eviction).
    * ``ttl`` is the default time-to-live in seconds; per-entry overrides allowed.
    * :meth:`get_or_set` / :meth:`aget_or_set` compute a missing value once
      even under concurrent misses (single-flight). Exceptions are not cached.
    """

    def __init__(
        self,
        maxsize: int = 1024,
        ttl: float = 60.0,
        *,
        name: str = "cache",
        clock: Clock = SYSTEM_CLOCK,
        events: EventBus | None = None,
    ) -> None:
        if not isinstance(maxsize, int) or maxsize < 1:
            raise ConfigurationError("maxsize must be an integer >= 1")
        if not ttl > 0:
            raise ConfigurationError("ttl must be > 0")
        self.maxsize = maxsize
        self.ttl = float(ttl)
        self.name = name
        self._clock = clock
        self._events = events
        self._data: OrderedDict[str, _Entry[V]] = OrderedDict()
        self._lock = threading.Lock()
        self._key_locks: dict[str, list[Any]] = {}
        self._inflight: dict[str, asyncio.Future[V]] = {}
        self._hits = self._misses = self._evictions = self._expirations = 0

    # -- basic operations -----------------------------------------------
    def _get_locked(self, key: str) -> Any:
        entry = self._data.get(key)
        if entry is None:
            return _MISSING
        if self._clock.monotonic() >= entry.expires_at:
            del self._data[key]
            self._expirations += 1
            return _MISSING
        self._data.move_to_end(key)
        return entry.value

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            value = self._get_locked(key)
            if value is _MISSING:
                self._misses += 1
                return default
            self._hits += 1
            return value

    def set(self, key: str, value: V, ttl: float | None = None) -> None:
        life = self.ttl if ttl is None else float(ttl)
        if not life > 0:
            raise ConfigurationError("ttl must be > 0")
        if not isinstance(key, str):
            raise ConfigurationError("cache keys must be strings")
        with self._lock:
            self._data[key] = _Entry(value, self._clock.monotonic() + life)
            self._data.move_to_end(key)
            evicted = 0
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
                self._evictions += 1
                evicted += 1
        if evicted:
            emit(self._events, "cache.evicted", self.name, count=evicted)

    def delete(self, key: str) -> bool:
        with self._lock:
            return self._data.pop(key, None) is not None

    def invalidate_prefix(self, prefix: str) -> int:
        """Remove all keys starting with ``prefix``. O(n) in cache size."""
        with self._lock:
            doomed = [k for k in self._data if k.startswith(prefix)]
            for k in doomed:
                del self._data[k]
            return len(doomed)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def purge_expired(self) -> int:
        now = self._clock.monotonic()
        with self._lock:
            doomed = [k for k, e in self._data.items() if now >= e.expires_at]
            for k in doomed:
                del self._data[k]
            self._expirations += len(doomed)
            return len(doomed)

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        with self._lock:
            return self._get_locked(key) is not _MISSING

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                self._hits, self._misses, self._evictions, self._expirations, len(self._data), self.maxsize
            )

    # -- single-flight ----------------------------------------------------
    def get_or_set(self, key: str, factory: Callable[[], V], ttl: float | None = None) -> V:
        value = self.get(key, _MISSING)
        if value is not _MISSING:
            return value  # type: ignore[no-any-return]
        with self._lock:
            slot = self._key_locks.get(key)
            if slot is None:
                slot = self._key_locks[key] = [threading.Lock(), 0]
            slot[1] += 1
        try:
            with slot[0]:
                with self._lock:
                    value = self._get_locked(key)
                if value is not _MISSING:
                    return value  # type: ignore[no-any-return]
                result = factory()
                self.set(key, result, ttl)
                return result
        finally:
            with self._lock:
                slot[1] -= 1
                if slot[1] == 0:
                    self._key_locks.pop(key, None)

    async def aget_or_set(self, key: str, factory: Callable[[], Awaitable[V]], ttl: float | None = None) -> V:
        """Async single-flight. Concurrent callers on one event loop share one factory call.

        If the leading caller is cancelled, waiting callers receive
        ``CancelledError`` only if they themselves are cancelled; otherwise the
        next waiter retries the factory.
        """
        while True:
            value = self.get(key, _MISSING)
            if value is not _MISSING:
                return value  # type: ignore[no-any-return]
            existing = self._inflight.get(key)
            if existing is not None:
                try:
                    return await asyncio.shield(existing)
                except asyncio.CancelledError:
                    if existing.cancelled():
                        continue  # leader was cancelled; try again
                    raise
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[V] = loop.create_future()
            self._inflight[key] = fut
            try:
                result = await factory()
            except BaseException as exc:
                if isinstance(exc, asyncio.CancelledError):
                    fut.cancel()
                else:
                    fut.set_exception(exc)
                    fut.exception()  # mark retrieved to avoid "never retrieved" warnings
                raise
            else:
                self.set(key, result, ttl)
                fut.set_result(result)
                return result
            finally:
                if self._inflight.get(key) is fut:
                    del self._inflight[key]
