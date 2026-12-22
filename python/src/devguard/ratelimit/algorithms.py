"""Token bucket, leaky bucket, fixed window and sliding window limiters.

All algorithms are pure state transitions over monotonic time, applied
atomically by the store, so they are exact under concurrency for the
in-memory store.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from .._clock import SYSTEM_CLOCK, Clock
from ..errors import ConfigurationError
from ..observability import EventBus
from .base import Decision, RateLimiter, RateLimitStore

__all__ = ["TokenBucket", "LeakyBucket", "FixedWindow", "SlidingWindow"]


def _positive(name: str, value: float) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not value > 0 or math.isinf(value):
        raise ConfigurationError(f"{name} must be a finite number > 0")
    return float(value)


@dataclass(frozen=True)
class _Bucket:
    level: float
    updated: float


class TokenBucket(RateLimiter[_Bucket]):
    """Allows bursts up to ``capacity``; refills ``refill_rate`` tokens/second.

    A new key starts full. Tokens are fractional internally; ``remaining``
    reports whole tokens.
    """

    def __init__(
        self,
        capacity: int,
        refill_rate: float,
        *,
        name: str = "token_bucket",
        clock: Clock = SYSTEM_CLOCK,
        store: RateLimitStore | None = None,
        events: EventBus | None = None,
    ) -> None:
        super().__init__(limit=capacity, name=name, clock=clock, store=store, events=events)
        self.capacity = capacity
        self.refill_rate = _positive("refill_rate", refill_rate)

    def _step(self, state: _Bucket | None, now: float, cost: int) -> tuple[_Bucket, Decision]:
        if state is None:
            tokens = float(self.capacity)
        else:
            elapsed = max(0.0, now - state.updated)  # tolerate non-monotonic clocks
            tokens = min(float(self.capacity), state.level + elapsed * self.refill_rate)
        if tokens >= cost:
            tokens -= cost
            return _Bucket(tokens, now), Decision(True, self.capacity, int(tokens), 0.0)
        retry_after = (cost - tokens) / self.refill_rate
        return _Bucket(tokens, now), Decision(False, self.capacity, int(tokens), retry_after)


class LeakyBucket(RateLimiter[_Bucket]):
    """Leaky bucket as a meter: requests add ``cost`` to a level that drains at
    ``leak_rate``/second; a request is rejected if it would overflow ``capacity``.
    Smooths traffic to ``leak_rate`` with at most ``capacity`` queued burst.
    """

    def __init__(
        self,
        capacity: int,
        leak_rate: float,
        *,
        name: str = "leaky_bucket",
        clock: Clock = SYSTEM_CLOCK,
        store: RateLimitStore | None = None,
        events: EventBus | None = None,
    ) -> None:
        super().__init__(limit=capacity, name=name, clock=clock, store=store, events=events)
        self.capacity = capacity
        self.leak_rate = _positive("leak_rate", leak_rate)

    def _step(self, state: _Bucket | None, now: float, cost: int) -> tuple[_Bucket, Decision]:
        level = 0.0
        if state is not None:
            level = max(0.0, state.level - max(0.0, now - state.updated) * self.leak_rate)
        if level + cost <= self.capacity:
            level += cost
            return _Bucket(level, now), Decision(True, self.capacity, int(self.capacity - level), 0.0)
        retry_after = (level + cost - self.capacity) / self.leak_rate
        return _Bucket(level, now), Decision(False, self.capacity, int(self.capacity - level), retry_after)


@dataclass(frozen=True)
class _Window:
    index: int
    count: int


class FixedWindow(RateLimiter[_Window]):
    """At most ``limit`` units per aligned window of ``window`` seconds.

    Simple and cheap, but allows up to ``2 * limit`` across a window boundary.
    """

    def __init__(
        self,
        limit: int,
        window: float,
        *,
        name: str = "fixed_window",
        clock: Clock = SYSTEM_CLOCK,
        store: RateLimitStore | None = None,
        events: EventBus | None = None,
    ) -> None:
        super().__init__(limit=limit, name=name, clock=clock, store=store, events=events)
        self.window = _positive("window", window)

    def _step(self, state: _Window | None, now: float, cost: int) -> tuple[_Window, Decision]:
        index = math.floor(now / self.window)
        count = state.count if state is not None and state.index == index else 0
        if count + cost <= self.limit:
            count += cost
            return _Window(index, count), Decision(True, self.limit, self.limit - count, 0.0)
        retry_after = (index + 1) * self.window - now
        return _Window(index, count), Decision(False, self.limit, self.limit - count, max(0.0, retry_after))


class SlidingWindow(RateLimiter["deque[float]"]):
    """Exact sliding-window log: at most ``limit`` units in any ``window`` seconds.

    Memory per key is bounded by ``limit`` timestamps.
    """

    def __init__(
        self,
        limit: int,
        window: float,
        *,
        name: str = "sliding_window",
        clock: Clock = SYSTEM_CLOCK,
        store: RateLimitStore | None = None,
        events: EventBus | None = None,
    ) -> None:
        super().__init__(limit=limit, name=name, clock=clock, store=store, events=events)
        self.window = _positive("window", window)

    def _step(self, state: deque[float] | None, now: float, cost: int) -> tuple[deque[float], Decision]:
        # The store applies steps under a per-store lock, so in-place mutation is safe.
        log: deque[float] = state if state is not None else deque(maxlen=self.limit)
        # Compare as ``t + window <= now`` (not ``t <= now - window``) so float rounding of
        # the subtraction cannot keep an expired entry alive.
        while log and log[0] + self.window <= now:
            log.popleft()
        if len(log) + cost <= self.limit:
            log.extend([now] * cost)
            return log, Decision(True, self.limit, self.limit - len(log), 0.0)
        # The request fits once enough of the oldest entries have expired.
        needed = len(log) + cost - self.limit
        retry_after = log[needed - 1] + self.window - now
        return log, Decision(False, self.limit, self.limit - len(log), max(0.0, retry_after))
