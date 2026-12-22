"""Request fingerprints, single-flight deduplication and idempotency.

Semantics
---------
* :func:`fingerprint` produces a SHA-256 (or HMAC-SHA-256) hex digest over a
  length-prefixed encoding of its inputs, so ``("ab", "c")`` and ``("a", "bc")``
  never collide by construction. Inputs are never stored or logged.
* :class:`SingleFlight` / :class:`AsyncSingleFlight` collapse *concurrent*
  identical calls into one execution. Nothing is cached after completion.
* :class:`IdempotencyGuard` remembers the *result* of a completed operation
  for ``ttl`` seconds. Replays with the same key and fingerprint return the
  stored result; the same key with a different fingerprint raises
  :class:`IdempotencyConflict`; a replay while the first call still runs
  raises :class:`IdempotencyInProgress`. Failed operations are not stored,
  so the client may retry them.

Limitations: the in-memory store is per process. Guarantees across processes
require a shared store implementing :class:`IdempotencyStore` with atomic
``begin``. Stored results are kept as Python objects; nothing is pickled.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import threading
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Generic, Literal, Protocol, TypeVar

from ._clock import SYSTEM_CLOCK, Clock
from .errors import ConfigurationError, IdempotencyConflict, IdempotencyInProgress
from .observability import EventBus, emit

__all__ = [
    "fingerprint",
    "SingleFlight",
    "AsyncSingleFlight",
    "IdempotencyStore",
    "MemoryIdempotencyStore",
    "IdempotencyGuard",
    "validate_idempotency_key",
]

T = TypeVar("T")

#: Headers that must never influence a fingerprint (they carry secrets or vary per hop).
SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization", "set-cookie",
                               "x-api-key"})


def _field(h: Any, data: bytes) -> None:
    h.update(len(data).to_bytes(8, "big"))
    h.update(data)


def fingerprint(
    method: str,
    path: str,
    body: bytes | str | None = None,
    *,
    headers: Mapping[str, str] | None = None,
    include_headers: Iterable[str] = (),
    scope: str = "",
    secret: bytes | None = None,
) -> str:
    """Stable fingerprint of a request.

    ``scope`` should identify the caller (user/tenant) so two callers never
    share a fingerprint. ``include_headers`` selects headers by name
    (case-insensitive); sensitive headers such as ``Authorization`` are
    rejected. Supply ``secret`` to use HMAC so fingerprints of low-entropy
    bodies cannot be brute-forced if leaked.
    """
    selected = sorted({name.lower() for name in include_headers})
    bad = SENSITIVE_HEADERS.intersection(selected)
    if bad:
        raise ConfigurationError("sensitive headers cannot be part of a fingerprint")
    h: Any = hmac.new(secret, digestmod=hashlib.sha256) if secret else hashlib.sha256()
    _field(h, b"devguard-fp-v1")
    _field(h, method.upper().encode())
    _field(h, path.encode("utf-8", "surrogatepass"))
    _field(h, scope.encode("utf-8", "surrogatepass"))
    if isinstance(body, str):
        body = body.encode("utf-8", "surrogatepass")
    _field(h, b"\x00" if body is None else b"\x01" + body)
    lowered = {k.lower(): v for k, v in (headers or {}).items()}
    for name in selected:
        _field(h, name.encode())
        _field(h, lowered.get(name, "").encode("utf-8", "surrogatepass"))
    return str(h.hexdigest())


class SingleFlight(Generic[T]):
    """Thread-based single-flight: concurrent ``do(key, fn)`` calls share one execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, _Call[T]] = {}

    def do(self, key: str, fn: Callable[[], T]) -> T:
        with self._lock:
            call = self._calls.get(key)
            leader = call is None
            if call is None:
                call = _Call()
                self._calls[key] = call
        if not leader:
            call.done.wait()
            if call.error is not None:
                raise call.error
            return call.result  # type: ignore[return-value]
        try:
            call.result = fn()
        except BaseException as exc:
            call.error = exc
            raise
        finally:
            with self._lock:
                self._calls.pop(key, None)
            call.done.set()
        return call.result

    def in_flight(self) -> int:
        with self._lock:
            return len(self._calls)


class _Call(Generic[T]):
    __slots__ = ("done", "error", "result")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: T | None = None
        self.error: BaseException | None = None


class AsyncSingleFlight(Generic[T]):
    """asyncio single-flight. A follower that is cancelled does not cancel the leader."""

    def __init__(self) -> None:
        self._calls: dict[str, asyncio.Future[T]] = {}

    async def do(self, key: str, fn: Callable[[], Awaitable[T]]) -> T:
        existing = self._calls.get(key)
        if existing is not None:
            return await asyncio.shield(existing)
        fut: asyncio.Future[T] = asyncio.get_running_loop().create_future()
        self._calls[key] = fut
        try:
            result = await fn()
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError):
                fut.cancel()
            else:
                fut.set_exception(exc)
                fut.exception()
            raise
        else:
            fut.set_result(result)
            return result
        finally:
            if self._calls.get(key) is fut:
                del self._calls[key]

    def in_flight(self) -> int:
        return len(self._calls)


# -- idempotency ---------------------------------------------------------

_MAX_IDEMPOTENCY_KEY = 255


def validate_idempotency_key(key: str) -> str:
    """Accept 1-255 printable ASCII characters without spaces."""
    if (
        not isinstance(key, str)
        or not 1 <= len(key) <= _MAX_IDEMPOTENCY_KEY
        or not all(33 <= ord(c) <= 126 for c in key)
    ):
        raise ConfigurationError("idempotency key must be 1-255 visible ASCII characters")
    return key


@dataclass
class _Record:
    fingerprint: str
    status: Literal["in_progress", "done"]
    result: Any
    expires_at: float


class IdempotencyStore(Protocol):
    def begin(self, key: str, fingerprint: str, now: float, ttl: float) -> _Record | None:
        """Atomically create an in-progress record, or return the existing live record."""
        ...

    def complete(self, key: str, result: Any, now: float, ttl: float) -> None: ...

    def release(self, key: str) -> None: ...


class MemoryIdempotencyStore:
    """Bounded per-process store. Oldest records are evicted first at capacity;
    in-progress records are never evicted."""

    def __init__(self, max_records: int = 10_000) -> None:
        if max_records < 1:
            raise ConfigurationError("max_records must be >= 1")
        self.max_records = max_records
        self._data: OrderedDict[str, _Record] = OrderedDict()
        self._lock = threading.Lock()

    def begin(self, key: str, fingerprint: str, now: float, ttl: float) -> _Record | None:
        with self._lock:
            rec = self._data.get(key)
            if rec is not None and rec.status == "done" and now >= rec.expires_at:
                del self._data[key]
                rec = None
            if rec is not None:
                return rec
            self._data[key] = _Record(fingerprint, "in_progress", None, now + ttl)
            self._evict()
            return None

    def complete(self, key: str, result: Any, now: float, ttl: float) -> None:
        with self._lock:
            rec = self._data.get(key)
            if rec is not None:
                rec.status = "done"
                rec.result = result
                rec.expires_at = now + ttl
                self._data.move_to_end(key)

    def release(self, key: str) -> None:
        with self._lock:
            rec = self._data.get(key)
            if rec is not None and rec.status == "in_progress":
                del self._data[key]

    def _evict(self) -> None:
        if len(self._data) <= self.max_records:
            return
        for k in list(self._data):
            if len(self._data) <= self.max_records:
                break
            if self._data[k].status == "done":
                del self._data[k]

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


class IdempotencyGuard:
    def __init__(self, *, ttl: float = 24 * 3600, store: IdempotencyStore | None = None,
                 clock: Clock = SYSTEM_CLOCK, name: str = "idempotency",
                 events: EventBus | None = None) -> None:
        if not ttl > 0:
            raise ConfigurationError("ttl must be > 0")
        self.ttl = float(ttl)
        self._store: IdempotencyStore = store if store is not None else MemoryIdempotencyStore()
        self._clock = clock
        self.name = name
        self._events = events

    def _begin(self, key: str, fp: str) -> tuple[bool, Any]:
        validate_idempotency_key(key)
        rec = self._store.begin(key, fp, self._clock.monotonic(), self.ttl)
        if rec is None:
            return True, None
        if not hmac.compare_digest(rec.fingerprint, fp):
            emit(self._events, "idempotency.conflict", self.name)
            raise IdempotencyConflict("idempotency key reused with a different request")
        if rec.status == "in_progress":
            raise IdempotencyInProgress("a request with this idempotency key is in progress")
        emit(self._events, "idempotency.replayed", self.name)
        return False, rec.result

    def execute(self, key: str, fingerprint: str, fn: Callable[[], T]) -> T:
        first, stored = self._begin(key, fingerprint)
        if not first:
            return stored  # type: ignore[no-any-return]
        try:
            result = fn()
        except BaseException:
            self._store.release(key)
            raise
        self._store.complete(key, result, self._clock.monotonic(), self.ttl)
        return result

    async def aexecute(self, key: str, fingerprint: str, fn: Callable[[], Awaitable[T]]) -> T:
        first, stored = self._begin(key, fingerprint)
        if not first:
            return stored  # type: ignore[no-any-return]
        try:
            result = await fn()
        except BaseException:
            self._store.release(key)
            raise
        self._store.complete(key, result, self._clock.monotonic(), self.ttl)
        return result
