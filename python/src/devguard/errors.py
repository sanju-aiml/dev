"""Exception hierarchy. Every DevGuard error derives from :class:`DevGuardError`.

Error messages never include request payloads, keys supplied by callers, or
other potentially sensitive values.
"""

from __future__ import annotations

__all__ = [
    "DevGuardError",
    "ConfigurationError",
    "RetryError",
    "CircuitOpenError",
    "RateLimitExceeded",
    "DeadlineExceeded",
    "IdempotencyConflict",
    "IdempotencyInProgress",
    "BulkheadFull",
    "StorageError",
]


class DevGuardError(Exception):
    """Base class for all DevGuard errors."""


class ConfigurationError(DevGuardError, ValueError):
    """Raised when a component is constructed with invalid settings."""


class RetryError(DevGuardError):
    """All retry attempts were exhausted. ``__cause__`` is the last failure."""

    def __init__(self, attempts: int, last_exception: BaseException | None) -> None:
        super().__init__(f"retry attempts exhausted after {attempts} attempt(s)")
        self.attempts = attempts
        self.last_exception = last_exception


class CircuitOpenError(DevGuardError):
    """The circuit breaker rejected the call without executing it."""

    def __init__(self, name: str, retry_after: float) -> None:
        super().__init__(f"circuit '{name}' is open; retry after {retry_after:.3f}s")
        self.name = name
        self.retry_after = retry_after


class RateLimitExceeded(DevGuardError):
    """A rate limiter rejected the request."""

    def __init__(self, retry_after: float, limit: int) -> None:
        super().__init__(f"rate limit exceeded; retry after {retry_after:.3f}s")
        self.retry_after = retry_after
        self.limit = limit


class DeadlineExceeded(DevGuardError, TimeoutError):
    """An operation did not complete before its deadline."""


class IdempotencyConflict(DevGuardError):
    """An idempotency key was reused with a different request fingerprint."""


class IdempotencyInProgress(DevGuardError):
    """A request with the same idempotency key is still executing."""


class BulkheadFull(DevGuardError):
    """The bulkhead has no free capacity."""

    def __init__(self, name: str, max_concurrent: int) -> None:
        super().__init__(f"bulkhead '{name}' is full ({max_concurrent} concurrent)")
        self.name = name
        self.max_concurrent = max_concurrent


class StorageError(DevGuardError):
    """A storage backend failed."""
