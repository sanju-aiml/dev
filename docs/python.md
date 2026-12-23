# Python guide (`devguard-toolkit`)

Python 3.10+. `from devguard import ...`. Times are in **seconds**. Every class below is
exported from `devguard` unless a module path is given.

## Retry

```python
from devguard import Retry, RetryPolicy, retry

policy = RetryPolicy(
    max_attempts=5,            # 1..100
    base_delay=0.1,            # first backoff cap
    max_delay=5.0,             # backoff ceiling
    multiplier=2.0,
    jitter="full",             # or "none"
    retry_on=(ConnectionError, TimeoutError),
    give_up_on=(PermissionError,),
    retry_if=lambda exc: True,
    max_total_delay=10.0,      # optional budget for all sleeps
    respect_retry_after=True,  # default: wait at least an error's retry_after
    retry_open_circuit=False,  # default: never retry CircuitOpenError
)
r = Retry(policy, name="inventory", on_retry=lambda info: log(info.attempt, info.delay))
r.call(fn, *args)          # sync
await r.acall(afn, *args)  # async

@retry(max_attempts=3, base_delay=0.2)
def get_user(uid): ...
```

- Delay before retry *n* is uniform in `[0, min(max_delay, base_delay * multiplier**(n-1))]`.
- Exhaustion raises `RetryError` (`.attempts`, `.last_exception`, `__cause__`).
- Exceptions excluded by `retry_on`/`give_up_on`/`retry_if` propagate unchanged.
- `CancelledError`, `KeyboardInterrupt`, `SystemExit`, `GeneratorExit` are never retried.
- Inside a `deadline_scope`, retry stops (raising `DeadlineExceeded`) when the next backoff would cross the deadline.
- `CircuitOpenError` is never retried unless `retry_open_circuit=True`, whatever `retry_on`/`retry_if` say.
- Errors with a numeric `retry_after` (`RateLimitExceeded`, `CircuitOpenError`, the httpx/requests
  `RetryableHTTPStatus` built from a `Retry-After` header) set the minimum wait. If that wait exceeds
  `max_delay`, retrying stops with `RetryError` instead of retrying early.
- Filters (`retry_on`, `give_up_on`, `retry_if`) are evaluated once per failure.
- `parse_retry_after(value)` parses a header value (seconds or HTTP-date); `retry_after_hint(exc)` reads the hint.
- Only idempotent requests should be retried. The HTTP integrations retry `GET`, `HEAD`, `OPTIONS`,
  `PUT`, `DELETE` and `TRACE` by default; for other operations pair retries with an `IdempotencyGuard`.

## CircuitBreaker

```python
cb = CircuitBreaker("payments", failure_threshold=5, recovery_timeout=30.0,
                    success_threshold=1, half_open_max_calls=1,
                    failure_on=(Exception,), ignore=(KeyError,), events=bus)
cb.call(fn)
await cb.acall(afn)

@cb                 # also works as a decorator
def charge(): ...

cb.state          # CircuitState.CLOSED / OPEN / HALF_OPEN
cb.snapshot()     # counters, in-flight probes, opened_at
cb.on_state_change(lambda old, new: ...)  # returns an unsubscribe function
cb.reset() ; cb.force_open()
```

Rejected calls raise `CircuitOpenError` with `.retry_after`. Cancellation and ignored
exceptions do not count as failures and release a half-open probe slot.

## Rate limiting

```python
from devguard import TokenBucket, LeakyBucket, FixedWindow, SlidingWindow, MemoryStore

tb = TokenBucket(capacity=100, refill_rate=50)          # burst 100, 50/s sustained
lb = LeakyBucket(capacity=20, leak_rate=10)             # smooth to 10/s
fw = FixedWindow(limit=1000, window=60)                 # cheap; up to 2x at boundaries
sw = SlidingWindow(limit=100, window=60)                # exact; O(limit) memory per key

decision = tb.acquire("user:42", cost=1)   # Decision(allowed, limit, remaining, retry_after)
tb.check("user:42")                        # raises RateLimitExceeded when denied
tb.wait("user:42", timeout=2.0)            # sleeps retry_after until allowed; raises if it would exceed 2s
await tb.wait_async("user:42", timeout=2.0)
TokenBucket(10, 5, store=MemoryStore(max_keys=50_000))
```

`wait`/`wait_async` never sleep past `timeout` (they raise `RateLimitExceeded` first). With no
timeout they wait indefinitely, so set one in request paths. Redis limiters have the same methods.

Redis (`pip install "devguard-toolkit[redis]"`):

```python
import redis
from devguard.ratelimit.redis import RedisTokenBucket, RedisFixedWindow, RedisSlidingWindow
limiter = RedisTokenBucket(redis.Redis(), capacity=100, refill_rate=50, prefix="myapp:rl")
```

Store failures raise `StorageError`; decide whether to fail open or closed.

## Cache

```python
from devguard import Cache, make_key
cache: Cache[dict] = Cache(maxsize=10_000, ttl=60)
key = make_key("profile", user_id, locale=locale)   # "profile:<sha256>"
cache.get(key) ; cache.set(key, value, ttl=30) ; cache.delete(key)
cache.invalidate_prefix("profile:") ; cache.purge_expired() ; cache.stats()
cache.get_or_set(key, lambda: load(user_id))            # single-flight across threads
await cache.aget_or_set(key, lambda: aload(user_id))    # single-flight within an event loop
```

Exceptions are never cached. `None` is a cacheable value: `get(key)` returns `None` for both a
cached `None` and a miss, so pass a sentinel default (`get(key, MISSING)`) or use `key in cache`
when the difference matters. `get_or_set` caches a `None` result.

## Timeouts

```python
from devguard import Deadline, deadline_scope, with_timeout, ThreadTimeout

with deadline_scope(2.0):              # retry and with_timeout honour it; scopes only shorten
    result = await with_timeout(lambda: fetch(), 0.5)   # cancels the task on timeout

with ThreadTimeout(max_workers=4) as tt:
    tt.call(blocking_fn, 1.0, arg)     # stops WAITING after 1s; the thread is not killed
```

## Request protection

```python
from devguard import fingerprint, IdempotencyGuard, SingleFlight, AsyncSingleFlight

fp = fingerprint("POST", "/charges", body, scope=user_id,
                 headers=req.headers, include_headers=["x-api-version"], secret=HMAC_KEY)
guard = IdempotencyGuard(ttl=24 * 3600)
guard.execute(idempotency_key, fp, lambda: create_charge())   # replay -> stored result
await guard.aexecute(idempotency_key, fp, acreate_charge)

sf = AsyncSingleFlight()
await sf.do(f"user:{uid}", lambda: load_user(uid))   # concurrent identical calls share one load
```

Idempotency semantics: same key + same fingerprint returns the stored result; same key +
different fingerprint raises `IdempotencyConflict`; a duplicate while the first call runs
raises `IdempotencyInProgress`; failures are not stored. Authorization, Cookie and
X-Api-Key headers can never be part of a fingerprint.

## Bulkhead

```python
from devguard import Bulkhead, AsyncBulkhead
bh = Bulkhead(max_concurrent=10, max_queue=20, max_wait=0.5)
bh.call(fn) ; await AsyncBulkhead(10).acall(afn)    # BulkheadFull when saturated
```

## Observability

```python
from devguard import EventBus, InMemoryMetrics, MetricsRecorder
bus = EventBus(on_handler_error=lambda event, exc: ...)
unsubscribe = bus.subscribe("circuit.state_changed", print)   # "*" for all events
metrics = InMemoryMetrics(max_series=1000)
MetricsRecorder(bus, metrics)   # devguard_events_total{type,source}

from devguard.contrib.otel import OpenTelemetryBridge   # pip install "devguard-toolkit[otel]"
OpenTelemetryBridge(bus)
```

Events: `retry.attempt_failed`, `retry.succeeded`, `retry.exhausted`, `circuit.state_changed`,
`circuit.rejected`, `ratelimit.rejected`, `cache.evicted`, `bulkhead.rejected`,
`idempotency.replayed`, `idempotency.conflict`.

## Policy

```python
from devguard import (AsyncBulkhead, Bulkhead, Cache, CircuitBreaker, Fallback, Policy, Retry,
                      RetryPolicy, TokenBucket, make_key)

DEFAULT = {"status": "unknown"}
common = dict(
    retry=Retry(RetryPolicy(max_attempts=3)),
    circuit_breaker=CircuitBreaker("profiles"),
    rate_limiter=TokenBucket(100, 50), rate_limit_key=lambda uid: uid,
    cache=Cache(maxsize=10_000, ttl=60), cache_key=lambda uid: make_key("u", uid),
    timeout=2.0,                                   # total deadline over all attempts
    fallback=Fallback(lambda exc: DEFAULT, on=(Exception,)),
)
sync_policy = Policy(**common, bulkhead=Bulkhead(10))
async_policy = Policy(**common, async_bulkhead=AsyncBulkhead(10), attempt_timeout=0.5)

sync_policy.call(fn, uid)
await async_policy.acall(afn, uid)
sync_policy.health()
```

`attempt_timeout` (a per-attempt timeout) needs cancellation, so it works only with `acall()`;
`call()` raises `ConfigurationError` when it is set.
