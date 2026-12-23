"""DevGuard: reliability primitives for Python services.

Public API is everything listed in ``__all__``; anything else is internal.
"""

from ._clock import SYSTEM_CLOCK, Clock, FakeClock, SystemClock
from .bulkhead import AsyncBulkhead, Bulkhead
from .cache import Cache, CacheStats, make_key
from .circuit_breaker import CircuitBreaker, CircuitSnapshot, CircuitState
from .errors import (
    BulkheadFull,
    CircuitOpenError,
    ConfigurationError,
    DeadlineExceeded,
    DevGuardError,
    IdempotencyConflict,
    IdempotencyInProgress,
    RateLimitExceeded,
    RetryError,
    StorageError,
)
from .observability import Event, EventBus, InMemoryMetrics, MetricsRecorder
from .policy import Fallback, Policy
from .protection import (
    AsyncSingleFlight,
    IdempotencyGuard,
    MemoryIdempotencyStore,
    SingleFlight,
    fingerprint,
)
from .ratelimit import (
    Decision,
    FixedWindow,
    LeakyBucket,
    MemoryStore,
    RateLimiter,
    SlidingWindow,
    TokenBucket,
)
from .retry import AttemptInfo, Retry, RetryPolicy, parse_retry_after, retry, retry_after_hint
from .timeout import Deadline, ThreadTimeout, current_deadline, deadline_scope, with_timeout

__version__ = "1.0.0"

__all__ = [
    "SYSTEM_CLOCK",
    "AsyncBulkhead",
    "AsyncSingleFlight",
    "AttemptInfo",
    "Bulkhead",
    "BulkheadFull",
    "Cache",
    "CacheStats",
    "CircuitBreaker",
    "CircuitOpenError",
    "CircuitSnapshot",
    "CircuitState",
    "Clock",
    "ConfigurationError",
    "Deadline",
    "DeadlineExceeded",
    "Decision",
    "DevGuardError",
    "Event",
    "EventBus",
    "FakeClock",
    "Fallback",
    "FixedWindow",
    "IdempotencyConflict",
    "IdempotencyGuard",
    "IdempotencyInProgress",
    "InMemoryMetrics",
    "LeakyBucket",
    "MemoryIdempotencyStore",
    "MemoryStore",
    "MetricsRecorder",
    "Policy",
    "RateLimitExceeded",
    "RateLimiter",
    "Retry",
    "RetryError",
    "RetryPolicy",
    "SingleFlight",
    "SlidingWindow",
    "StorageError",
    "SystemClock",
    "ThreadTimeout",
    "TokenBucket",
    "__version__",
    "current_deadline",
    "deadline_scope",
    "fingerprint",
    "make_key",
    "parse_retry_after",
    "retry_after_hint",
    "retry",
    "with_timeout",
]
