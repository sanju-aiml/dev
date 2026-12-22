# Architecture

DevGuard is two independent packages with one design:

```
python/src/devguard/            typescript/src/
  _clock.py      Clock            clock.ts
  errors.py      error hierarchy  errors.ts
  observability.py EventBus, metrics observability.ts
  retry.py                        retry.ts
  circuit_breaker.py              circuitBreaker.ts
  ratelimit/ (base, algorithms, redis)  rateLimit.ts
  cache.py                        cache.ts
  timeout.py                      timeout.ts
  protection.py  fingerprint, single-flight, idempotency  protection.ts
  bulkhead.py                     bulkhead.ts
  policy.py      composition      policy.ts
  integrations/  asgi, httpx, requests    integrations/ express, fetch, axios
  contrib/otel.py
spec/conformance.json   shared behaviour fixtures replayed by both test suites
```

## Design rules

- **No global mutable state.** Every component is an object you construct. There is no
  default event bus, registry or singleton store. (`SYSTEM_CLOCK` is a stateless object.)
- **Injectable time and randomness.** Every time-dependent component takes a `clock`;
  retry takes a `random` source. Tests use `FakeClock` and never sleep for real except
  where the behaviour under test *is* a real timer (asyncio/AbortSignal timeouts).
- **Immutable configuration.** `RetryPolicy` is a frozen dataclass; other components
  validate their settings once in the constructor and expose them read-only.
  Invalid settings raise `ConfigurationError` (a `ValueError` subclass in Python).
- **Bounded memory.** Every store has a cap: limiter stores (`max_keys`, LRU), cache
  (`maxsize`), idempotency store (`max_records`), metrics (`max_series`), event bus
  (`max_handlers`), sliding-window logs (`limit` entries per key), bulkhead queues (`max_queue`).
- **Predictable errors.** All errors derive from `DevGuardError`. A component either
  raises its own error type or re-raises the caller's exception unchanged. Messages never
  contain request payloads or caller-supplied keys.
- **Minimal dependencies.** Neither core package has runtime dependencies. Integrations
  import their framework lazily (Python) or depend only on structural types (TypeScript).

## Policy execution order

```
fallback -> cache -> rate limit -> bulkhead -> total timeout -> retry
         -> circuit breaker -> attempt timeout -> function
```

Why this order:

| Decision | Reason |
|---|---|
| Fallback outermost | It should see every failure, including rate-limit and bulkhead rejections. |
| Cache before rate limit | A cache hit does not spend downstream quota. |
| Rate limit outside retry | One logical call costs one unit; retries do not multiply quota use. |
| Bulkhead outside retry | A call keeps its slot across attempts instead of re-queuing. |
| Total timeout outside retry | All attempts share one deadline; retry stops early when the next backoff would cross it. |
| Breaker inside retry | Each attempt counts toward the failure threshold; an open circuit stops retrying (`CircuitOpenError` is never retried by default). |
| Attempt timeout innermost | A hung attempt is cancelled and retried, and counts as a breaker failure. |

The order is fixed. A configurable order would make it easy to, for example, retry
outside the rate limiter and multiply load during an outage.

**Caching and authorization.** `Policy` refuses a cache without an explicit `cache_key` /
`cacheKey` function. DevGuard does not derive keys from arguments, because it cannot know
which request attributes (user, tenant, permissions, locale) change the response. Build
keys that include the caller's identity, for example with `make_key("profile", user_id)`.

## Concurrency guarantees

| Component | Python | TypeScript |
|---|---|---|
| Circuit breaker | All transitions under a `threading.Lock`, never held across `await`: safe across threads and event-loop tasks. Half-open admits at most `half_open_max_calls` probes. | Single-threaded event loop; transitions are atomic between awaits. |
| Memory rate limiters | Exact under thread contention (one lock per store). | Exact (synchronous state updates). |
| Redis rate limiters | Each decision is one Lua script: atomic per key on the server. | Not available yet. |
| Cache | Thread-safe. `get_or_set` single-flights per key across threads; `aget_or_set` single-flights per key within one event loop. | `getOrSet` single-flights per key. |
| Idempotency guard | Atomic `begin` per process. Cross-process guarantees need a shared `IdempotencyStore` with atomic `begin`. | Same. |
| Bulkhead | `Bulkhead`: threads (`Condition`); `AsyncBulkhead`: one event loop. | One event loop. |
| Event bus | Thread-safe subscribe/emit; handlers run synchronously in the emitting thread. | Synchronous handlers. |

## Storage interfaces

- `RateLimitStore.update(key, step)` must apply `step` atomically per key. `MemoryStore`
  is the in-process implementation; Redis limiters implement the algorithms as Lua scripts.
- `IdempotencyStore` has `begin(key, fingerprint, now, ttl)`, `complete(...)`, `release(key)`.
  `begin` must atomically create an in-progress record or return the existing live one.

### Distributed consistency (Redis)

- Time comes from the calling process (milliseconds since the Unix epoch by default).
  Clients need synchronized clocks (NTP); skew shifts window boundaries by the skew.
- Each key is atomic on its shard; there is no cross-key or cross-shard coordination.
- When Redis is unreachable a `StorageError` is raised. The ASGI and Express middlewares
  fail closed (503) unless `fail_open` / `failOpen` is set; choose deliberately.
- Keys longer than 128 characters or containing control characters are replaced by their
  SHA-256 digest, so caller input cannot create unbounded or malformed Redis keys.

## Language differences

| Topic | Python | TypeScript | Why |
|---|---|---|---|
| Units | seconds (floats) | milliseconds | Each runtime's convention (`time.monotonic`, `performance.now`). |
| Cancellation | `asyncio.CancelledError`; sync code cannot be interrupted | `AbortSignal` passed to your function | Runtime capabilities differ. |
| Sync timeouts | `ThreadTimeout` stops *waiting*; the worker thread runs to completion | n/a (everything is async) | CPython cannot kill a thread. |
| Sync API | `call()` and `acall()` | `execute()` only (async) | JavaScript I/O is async. |
| Errors not retried | `CancelledError`, `KeyboardInterrupt`, `SystemExit`, `GeneratorExit`, `CircuitOpenError` | abort errors, `CircuitOpenError` | Mirrors each runtime's "stop now" signals. |
| Retry filters | `retry_on`, `give_up_on`, `retry_if` | `retryIf` | Python exceptions are class-based; JS errors often are not. |
| Bulkhead | separate `Bulkhead` (threads) and `AsyncBulkhead` | one `Bulkhead` | Python has two concurrency models. |
| Redis limiters, OTel bridge | included | roadmap | Shipped where they are tested. |
| Fingerprints | identical algorithm and output | identical | Verified by `spec/conformance.json`. |
