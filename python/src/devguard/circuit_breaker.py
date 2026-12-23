"""Thread-safe and asyncio-safe circuit breaker.

State machine::

    CLOSED --(failure_threshold consecutive failures)--> OPEN
    OPEN --(recovery_timeout elapsed)--> HALF_OPEN
    HALF_OPEN --(success_threshold successes)--> CLOSED
    HALF_OPEN --(any failure)--> OPEN

In HALF_OPEN at most ``half_open_max_calls`` probes run concurrently; other
calls are rejected with :class:`~devguard.errors.CircuitOpenError`.
Every admitted call is tagged with the breaker's state generation; a result that
arrives after the state has changed (a stale in-flight call) is ignored, so it can
neither close the circuit nor count toward a later failure streak.
All transitions happen inside a lock and never across an ``await``, so the
same instance is safe to share between threads and event-loop tasks.
"""

from __future__ import annotations

import asyncio
import enum
import functools
import inspect
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from ._clock import SYSTEM_CLOCK, Clock
from .errors import CircuitOpenError, ConfigurationError
from .observability import EventBus, emit

__all__ = ["CircuitState", "CircuitBreaker", "CircuitSnapshot"]

T = TypeVar("T")


class CircuitState(str, enum.Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class CircuitSnapshot:
    name: str
    state: CircuitState
    consecutive_failures: int
    half_open_successes: int
    half_open_in_flight: int
    opened_at: float | None


_Listener = Callable[[CircuitState, CircuitState], None]
_Transition = tuple[CircuitState, CircuitState, list[_Listener]]


class CircuitBreaker:
    def __init__(
        self,
        name: str = "circuit",
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 30.0,
        success_threshold: int = 1,
        half_open_max_calls: int = 1,
        failure_on: tuple[type[BaseException], ...] = (Exception,),
        ignore: tuple[type[BaseException], ...] = (),
        clock: Clock = SYSTEM_CLOCK,
        events: EventBus | None = None,
    ) -> None:
        if failure_threshold < 1:
            raise ConfigurationError("failure_threshold must be >= 1")
        if recovery_timeout <= 0:
            raise ConfigurationError("recovery_timeout must be > 0")
        if success_threshold < 1:
            raise ConfigurationError("success_threshold must be >= 1")
        if half_open_max_calls < 1:
            raise ConfigurationError("half_open_max_calls must be >= 1")
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.success_threshold = success_threshold
        self.half_open_max_calls = half_open_max_calls
        self.failure_on = failure_on
        self.ignore = ignore
        self._clock = clock
        self._events = events
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._half_open_successes = 0
        self._half_open_in_flight = 0
        self._opened_at: float | None = None
        self._listeners: list[_Listener] = []
        self._generation = 0
        self.listener_errors = 0

    # -- inspection -------------------------------------------------------
    @property
    def state(self) -> CircuitState:
        with self._lock:
            self._maybe_half_open()
            return self._state

    def snapshot(self) -> CircuitSnapshot:
        with self._lock:
            self._maybe_half_open()
            return CircuitSnapshot(
                self.name,
                self._state,
                self._failures,
                self._half_open_successes,
                self._half_open_in_flight,
                self._opened_at,
            )

    def on_state_change(self, listener: _Listener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def remove() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return remove

    # -- state machine (call with lock held) -------------------------------
    def _transition(self, new: CircuitState) -> list[_Transition]:
        old = self._state
        if old is new:
            return []
        self._state = new
        self._generation += 1
        if new is CircuitState.OPEN:
            self._opened_at = self._clock.monotonic()
            self._half_open_successes = 0
        elif new is CircuitState.HALF_OPEN:
            self._half_open_successes = 0
            self._half_open_in_flight = 0
        else:
            self._failures = 0
            self._opened_at = None
            self._half_open_successes = 0
        return [(old, new, list(self._listeners))]

    def _maybe_half_open(self) -> list[_Transition]:
        if (
            self._state is CircuitState.OPEN
            and self._opened_at is not None
            and self._clock.monotonic() - self._opened_at >= self.recovery_timeout
        ):
            return self._transition(CircuitState.HALF_OPEN)
        return []

    def _notify(self, pending: list[_Transition]) -> None:
        # Called outside the lock so listeners may inspect the breaker.
        for old, new, listeners in pending:
            emit(self._events, "circuit.state_changed", self.name, old=old.value, new=new.value)
            for listener in listeners:
                try:
                    listener(old, new)
                except Exception:  # listener isolation: count, never propagate
                    with self._lock:
                        self.listener_errors += 1

    def _acquire(self) -> tuple[bool, int]:
        """Admit a call. Returns (is half-open probe, state generation at admission)."""
        rejection: CircuitOpenError | None = None
        probe = False
        with self._lock:
            pending = self._maybe_half_open()
            state = self._state
            generation = self._generation
            if state is CircuitState.HALF_OPEN and self._half_open_in_flight < self.half_open_max_calls:
                self._half_open_in_flight += 1
                probe = True
            elif state is not CircuitState.CLOSED:
                retry_after = 0.0
                if state is CircuitState.OPEN and self._opened_at is not None:
                    elapsed = self._clock.monotonic() - self._opened_at
                    retry_after = max(0.0, self.recovery_timeout - elapsed)
                rejection = CircuitOpenError(self.name, retry_after)
        self._notify(pending)
        if rejection is not None:
            emit(self._events, "circuit.rejected", self.name, state=state.value)
            raise rejection
        return probe, generation

    def _record(self, ticket: tuple[bool, int], exc: BaseException | None) -> None:
        probe, generation = ticket
        pending: list[_Transition] = []
        is_failure = (
            exc is not None
            and isinstance(exc, self.failure_on)
            and not isinstance(exc, self.ignore)
            and not isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit))
        )
        neutral = exc is not None and not is_failure
        with self._lock:
            if generation != self._generation:
                # Admitted before the last state change: its probe slot was already
                # reset and its outcome describes an earlier period. Ignore it.
                return
            if probe:
                self._half_open_in_flight = max(0, self._half_open_in_flight - 1)
            if self._state is CircuitState.HALF_OPEN and probe:
                if is_failure:
                    pending = self._transition(CircuitState.OPEN)
                elif not neutral:
                    self._half_open_successes += 1
                    if self._half_open_successes >= self.success_threshold:
                        pending = self._transition(CircuitState.CLOSED)
            elif self._state is CircuitState.CLOSED:
                if is_failure:
                    self._failures += 1
                    if self._failures >= self.failure_threshold:
                        pending = self._transition(CircuitState.OPEN)
                elif not neutral:
                    self._failures = 0
        self._notify(pending)

    # -- public API ---------------------------------------------------------
    def call(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        ticket = self._acquire()
        try:
            result = fn(*args, **kwargs)
        except BaseException as exc:
            self._record(ticket, exc)
            raise
        self._record(ticket, None)
        return result

    async def acall(self, fn: Callable[..., Awaitable[T]], /, *args: Any, **kwargs: Any) -> T:
        ticket = self._acquire()
        try:
            result = await fn(*args, **kwargs)
        except BaseException as exc:
            self._record(ticket, exc)
            raise
        self._record(ticket, None)
        return result

    def reset(self) -> None:
        with self._lock:
            pending = self._transition(CircuitState.CLOSED)
            if not pending:
                self._generation += 1  # discard in-flight results even when already closed
            self._failures = 0
        self._notify(pending)

    def force_open(self) -> None:
        with self._lock:
            pending = self._transition(CircuitState.OPEN)
        self._notify(pending)

    def __call__(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                return await self.acall(fn, *args, **kwargs)

            return async_wrapper

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            return self.call(fn, *args, **kwargs)

        return wrapper
