"""Retry with capped exponential backoff and full jitter."""

from __future__ import annotations

import asyncio
import functools
import inspect
import random as _random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, cast

from ._clock import SYSTEM_CLOCK, Clock
from .errors import CircuitOpenError, ConfigurationError, DeadlineExceeded, RetryError
from .observability import EventBus, emit
from .timeout import current_deadline

__all__ = ["RetryPolicy", "Retry", "AttemptInfo", "retry"]

T = TypeVar("T")

#: Exceptions that are never retried, whatever ``retry_on`` says.
NEVER_RETRY: tuple[type[BaseException], ...] = (
    asyncio.CancelledError,
    KeyboardInterrupt,
    SystemExit,
    GeneratorExit,
)


@dataclass(frozen=True)
class AttemptInfo:
    """Metadata about a failed attempt that is about to be retried."""

    attempt: int
    delay: float
    exception: BaseException
    elapsed: float


@dataclass(frozen=True)
class RetryPolicy:
    """Immutable retry configuration.

    Delay before retry ``n`` (1-based) is ``min(max_delay, base_delay * multiplier**(n-1))``;
    with ``jitter="full"`` the actual delay is uniform in ``[0, that cap]``
    (AWS "full jitter"), which spreads synchronized clients apart.
    """

    max_attempts: int = 3
    base_delay: float = 0.1
    max_delay: float = 10.0
    multiplier: float = 2.0
    jitter: Literal["full", "none"] = "full"
    retry_on: tuple[type[BaseException], ...] = (Exception,)
    give_up_on: tuple[type[BaseException], ...] = (CircuitOpenError,)
    """Never retried. By default an open circuit is not retried: retrying it only adds load."""
    retry_if: Callable[[BaseException], bool] | None = None
    max_total_delay: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.max_attempts, int) or self.max_attempts < 1:
            raise ConfigurationError("max_attempts must be an integer >= 1")
        if self.max_attempts > 100:
            raise ConfigurationError("max_attempts above 100 is almost certainly a retry storm")
        if self.base_delay < 0 or self.max_delay < 0:
            raise ConfigurationError("delays must be non-negative")
        if self.max_delay < self.base_delay:
            raise ConfigurationError("max_delay must be >= base_delay")
        if self.multiplier < 1:
            raise ConfigurationError("multiplier must be >= 1")
        if self.jitter not in ("full", "none"):
            raise ConfigurationError("jitter must be 'full' or 'none'")
        if self.max_total_delay is not None and self.max_total_delay < 0:
            raise ConfigurationError("max_total_delay must be non-negative")

    def backoff_cap(self, attempt: int) -> float:
        """Upper bound of the delay after failed attempt ``attempt`` (1-based)."""
        # Avoid float overflow for large exponents.
        exp = min(attempt - 1, 1024)
        try:
            raw = self.base_delay * (self.multiplier**exp)
        except OverflowError:
            raw = self.max_delay
        return min(self.max_delay, raw)

    def should_retry(self, exc: BaseException) -> bool:
        if isinstance(exc, NEVER_RETRY):
            return False
        if self.give_up_on and isinstance(exc, self.give_up_on):
            return False
        if not isinstance(exc, self.retry_on):
            return False
        if self.retry_if is not None and not self.retry_if(exc):
            return False
        return True


@dataclass
class Retry:
    """Executes callables according to a :class:`RetryPolicy`.

    Use ``call``/``acall`` directly or as a decorator (sync or async functions).
    """

    policy: RetryPolicy = field(default_factory=RetryPolicy)
    name: str = "retry"
    clock: Clock = SYSTEM_CLOCK
    random: Callable[[], float] = _random.random
    on_retry: Callable[[AttemptInfo], None] | None = None
    events: EventBus | None = None

    def _delay(self, attempt: int) -> float:
        cap = self.policy.backoff_cap(attempt)
        if self.policy.jitter == "full":
            r = self.random()
            if not 0.0 <= r <= 1.0:
                raise ConfigurationError("random source must return values in [0, 1]")
            return cap * r
        return cap

    def _plan(self, attempt: int, exc: BaseException, start: float, slept: float) -> float | bool:
        """Return the delay before the next attempt, or ``False``/``True`` to stop
        (``True`` meaning the active deadline is what stopped it)."""
        if attempt >= self.policy.max_attempts or not self.policy.should_retry(exc):
            return False
        delay = self._delay(attempt)
        if self.policy.max_total_delay is not None and slept + delay > self.policy.max_total_delay:
            return False
        deadline = current_deadline()
        if deadline is not None and deadline.remaining() <= delay:
            return True
        info = AttemptInfo(attempt, delay, exc, self.clock.monotonic() - start)
        emit(
            self.events,
            "retry.attempt_failed",
            self.name,
            attempt=attempt,
            delay=delay,
            error=type(exc).__name__,
        )
        if self.on_retry is not None:
            self.on_retry(info)
        return delay

    def _give_up(self, attempt: int, exc: BaseException, deadline_stop: bool) -> BaseException:
        emit(self.events, "retry.exhausted", self.name, attempts=attempt, error=type(exc).__name__)
        if not self.policy.should_retry(exc):
            return exc
        deadline = current_deadline()
        if deadline_stop or (deadline is not None and deadline.expired()):
            err: BaseException = DeadlineExceeded("deadline exceeded while retrying")
        else:
            err = RetryError(attempt, exc)
        err.__cause__ = exc
        return err

    def call(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        start = self.clock.monotonic()
        slept = 0.0
        attempt = 0
        while True:
            attempt += 1
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                delay = self._plan(attempt, exc, start, slept)
                if isinstance(delay, bool):
                    err = self._give_up(attempt, exc, delay)
                    if err is exc:
                        raise
                    raise err from exc
                self.clock.sleep(delay)
                slept += delay
                continue
            if attempt > 1:
                emit(self.events, "retry.succeeded", self.name, attempts=attempt)
            return result

    async def acall(self, fn: Callable[..., Awaitable[T]], /, *args: Any, **kwargs: Any) -> T:
        start = self.clock.monotonic()
        slept = 0.0
        attempt = 0
        while True:
            attempt += 1
            try:
                result = await fn(*args, **kwargs)
            except BaseException as exc:
                delay = self._plan(attempt, exc, start, slept)
                if isinstance(delay, bool):
                    err = self._give_up(attempt, exc, delay)
                    if err is exc:
                        raise
                    raise err from exc
                await self.clock.asleep(delay)  # CancelledError propagates from here
                slept += delay
                continue
            if attempt > 1:
                emit(self.events, "retry.succeeded", self.name, attempts=attempt)
            return result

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


def retry(**options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator shortcut: ``@retry(max_attempts=5, base_delay=0.2)``.

    Keys accepted by :class:`RetryPolicy` configure the policy; ``name``,
    ``clock``, ``random``, ``on_retry`` and ``events`` configure the executor.
    """
    executor_keys = {"name", "clock", "random", "on_retry", "events"}
    executor_opts = {k: v for k, v in options.items() if k in executor_keys}
    policy_opts = {k: v for k, v in options.items() if k not in executor_keys}
    return cast(
        Callable[[Callable[..., Any]], Callable[..., Any]],
        Retry(policy=RetryPolicy(**policy_opts), **executor_opts),
    )
