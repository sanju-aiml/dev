# TypeScript guide (`@sanju-aiml/devguard`)

Node.js 18+, ESM and CommonJS, full type declarations. Times are in **milliseconds**.
Subpath exports: `@sanju-aiml/devguard/express`, `/fetch`, `/axios`.

## Retry

```ts
const retry = new Retry({
  maxAttempts: 5, baseDelayMs: 100, maxDelayMs: 5000, multiplier: 2, jitter: "full",
  retryIf: (err) => !(err instanceof TypeError),
  maxTotalDelayMs: 10_000, onRetry: ({ attempt, delayMs }) => {}, events: bus,
  respectRetryAfter: true,   // default: wait at least an error's retry-after
  retryOpenCircuit: false,   // default: never retry CircuitOpenError
});
await retry.execute(({ attempt, signal }) => call(signal), { signal, deadline });
const wrapped = retry.wrap(callApi);
```

Abort errors (`AbortError`, `TimeoutError`) and aborts of the passed signal are never
retried; an abort during backoff ends the wait immediately.

`CircuitOpenError` is never retried unless `retryOpenCircuit: true`, whatever `retryIf` returns.
`retryIf` runs once per failure. Errors with `retryAfterMs` (`RateLimitExceeded`, `CircuitOpenError`,
`RetryableHttpStatus` from `/fetch`) or a `Retry-After` header on `error.response` (axios) set the
minimum wait; if it exceeds `maxDelayMs`, retrying stops with `RetryError`. `parseRetryAfter(value)`
and `retryAfterHint(err)` are exported.

## CircuitBreaker

```ts
const cb = new CircuitBreaker({ name: "payments", failureThreshold: 5, recoveryTimeoutMs: 30_000,
  successThreshold: 1, halfOpenMaxCalls: 1, isFailure: (e) => true, events: bus });
await cb.execute(() => call());
cb.state; cb.snapshot(); cb.onStateChange((from, to) => {}); cb.reset(); cb.forceOpen();
```

## Rate limiting

```ts
new TokenBucket(100, 50);         // capacity, refill per second
new LeakyBucket(20, 10);          // capacity, leak per second
new FixedWindow(1000, 60_000);    // limit, windowMs
new SlidingWindow(100, 60_000);   // exact, O(limit) per key
limiter.acquire("user:42");       // { allowed, limit, remaining, retryAfterMs }
limiter.check("user:42");         // throws RateLimitExceeded
await limiter.wait("user:42", 1, { timeoutMs: 2000, signal });  // sleeps until allowed
new TokenBucket(10, 5, { store: new MemoryStore(50_000) });
```

`wait` never sleeps past `timeoutMs` (it throws `RateLimitExceeded` first) and rejects when
`signal` aborts. Without a timeout it waits indefinitely.

## Cache

```ts
const cache = new Cache<User>({ maxSize: 10_000, ttlMs: 60_000 });
const key = makeKey("user", userId, { locale });
await cache.getOrSet(key, () => loadUser(userId));   // single-flight; rejections not cached
cache.invalidatePrefix("user:"); cache.stats();
```

`undefined` is a cacheable value. `get` returns `undefined` for a miss too, so use `has(key)`
when the difference matters; `getOrSet` caches an `undefined` result.

## Timeouts

```ts
await withTimeout((signal) => fetch(url, { signal }), 2000, { signal: parentSignal });
const d = Deadline.after(5000); d.remaining(); d.check();
const { signal, dispose } = anySignal([a, b]);
```

`withTimeout` aborts the signal and rejects with `DeadlineExceeded`. Work that ignores the
signal keeps running; JavaScript cannot stop a promise.

## Request protection

```ts
const fp = fingerprint("POST", "/charges", body, { scope: userId, includeHeaders: ["x-api-version"], headers, secret });
const guard = new IdempotencyGuard({ ttlMs: 24 * 3600 * 1000 });
await guard.execute(idempotencyKey, fp, () => createCharge());
await new SingleFlight<User>().do(`user:${id}`, () => loadUser(id));
```

Fingerprints are byte-for-byte identical to the Python implementation.

## Bulkhead, observability, policy

```ts
const bulkhead = new Bulkhead(10, { maxQueue: 20, maxWaitMs: 500 });
const bus = new EventBus(); new MetricsRecorder(bus, new InMemoryMetrics());
const policy = new Policy<[string]>({
  retry, circuitBreaker: cb, rateLimiter: limiter, rateLimitKey: (id) => id,
  cache, cacheKey: (id) => makeKey("user", id), bulkhead, timeoutMs: 2000, attemptTimeoutMs: 500,
  fallback: (err) => DEFAULT,
});
await policy.execute((signal, id) => loadUser(id, signal), [id], { signal });
policy.health();
```
