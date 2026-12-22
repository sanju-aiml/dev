# Migration guide

## From earlier DevGuard code

1.0.0 is the first published version, written fresh (see engineering-audit.md). If you used
an earlier unpublished DevGuard codebase, compare your imports with api-inventory.md. Notable
1.0 conventions that may differ:

- Python durations are **seconds**; TypeScript durations are **milliseconds** (`...Ms` names).
- `Policy` requires an explicit cache key function when a cache is configured.
- `CircuitOpenError` is not retried by default; pass `give_up_on=()` (Python) or a custom
  `retryIf` (TypeScript) if you really want to retry it.
- Errors are raised as `RetryError` after exhaustion, with the last error as `__cause__` / `cause`.

## From tenacity (Python)

| tenacity | DevGuard |
|---|---|
| `@retry(stop=stop_after_attempt(3))` | `@retry(max_attempts=3)` |
| `wait_random_exponential(multiplier=0.1, max=5)` | `RetryPolicy(base_delay=0.1, max_delay=5, jitter="full")` |
| `retry=retry_if_exception_type(IOError)` | `retry_on=(IOError,)` |
| `reraise=True` | catch `RetryError` and use `.last_exception`, or `except RetryError as e: raise e.last_exception` |
| `before_sleep=...` | `on_retry=lambda info: ...` |

## From pybreaker (Python)

| pybreaker | DevGuard |
|---|---|
| `CircuitBreaker(fail_max=5, reset_timeout=60)` | `CircuitBreaker(failure_threshold=5, recovery_timeout=60)` |
| `exclude=[KeyError]` | `ignore=(KeyError,)` |
| `breaker.call(fn)` / `@breaker` | same |
| `CircuitBreakerError` | `CircuitOpenError` |

## From p-retry / opossum (TypeScript)

| Library | DevGuard |
|---|---|
| `pRetry(fn, { retries: 2 })` | `new Retry({ maxAttempts: 3 }).execute(fn)` (attempts include the first call) |
| `new CircuitBreaker(fn, { errorThresholdPercentage })` (opossum) | `new CircuitBreaker({ failureThreshold })`: DevGuard counts consecutive failures, not a percentage |
| opossum `timeout` | `Policy({ attemptTimeoutMs })` |
