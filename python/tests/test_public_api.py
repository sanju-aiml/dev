"""Public API compatibility: removing or renaming any of these is a breaking change."""

import inspect

import devguard

EXPECTED = {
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
    "SYSTEM_CLOCK",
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
}


def test_all_exports_present() -> None:
    assert set(devguard.__all__) == EXPECTED
    for name in EXPECTED:
        assert hasattr(devguard, name), name


def test_errors_share_base() -> None:
    for name in (
        "RetryError",
        "CircuitOpenError",
        "RateLimitExceeded",
        "DeadlineExceeded",
        "IdempotencyConflict",
        "BulkheadFull",
        "ConfigurationError",
        "StorageError",
    ):
        assert issubclass(getattr(devguard, name), devguard.DevGuardError)
    assert issubclass(devguard.DeadlineExceeded, TimeoutError)
    assert issubclass(devguard.ConfigurationError, ValueError)


def test_key_signatures_stable() -> None:
    assert list(inspect.signature(devguard.TokenBucket).parameters)[:2] == ["capacity", "refill_rate"]
    assert list(inspect.signature(devguard.Cache).parameters)[:2] == ["maxsize", "ttl"]
    assert "failure_threshold" in inspect.signature(devguard.CircuitBreaker).parameters


def test_version() -> None:
    assert devguard.__version__ == "1.0.0"


def test_core_has_no_third_party_imports() -> None:
    import subprocess
    import sys

    code = (
        "import sys, devguard; bad=[m for m in ('httpx','requests','redis','starlette','opentelemetry')"
        " if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
