# DevGuard

Reliability primitives for Python and TypeScript services: retry, circuit breaking,
rate limiting, caching, timeouts, request protection, bulkheads and observability,
with the same concepts and documented behaviour in both languages.

[![CI](https://github.com/sanju-aiml/dev/actions/workflows/ci.yml/badge.svg)](https://github.com/sanju-aiml/dev/actions/workflows/ci.yml)
[![Security](https://github.com/sanju-aiml/dev/actions/workflows/security.yml/badge.svg)](https://github.com/sanju-aiml/dev/actions/workflows/security.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> Status: 1.0.0 release candidate. Not yet published to PyPI or npm.

## Problems it solves

| Problem | DevGuard primitive |
|---|---|
| Transient network errors | `Retry` with capped exponential backoff and full jitter |
| A failing dependency drags everything down | `CircuitBreaker` (closed / open / half-open, single probe) |
| Bursts overload you or a partner API | `TokenBucket`, `LeakyBucket`, `FixedWindow`, `SlidingWindow` (memory or Redis) |
| Repeated identical reads | `Cache` (TTL + LRU, single-flight on concurrent misses) |
| Hanging calls | `Deadline`, `with_timeout` / `withTimeout` (cancellation via asyncio / AbortSignal) |
| Duplicate submissions, thundering herds | `fingerprint`, `IdempotencyGuard`, `SingleFlight` |
| One slow dependency exhausts all workers | `Bulkhead` with bounded queue |
| "What is my retry layer doing?" | Non-global `EventBus`, bounded `InMemoryMetrics`, OpenTelemetry bridge (Python) |
| Combining all of the above in the right order | `Policy` |

## Architecture

```
        caller
          |
   +------v-------+   fixed order, each stage optional
   |   fallback   |
   |    cache     |   hit returns early, no downstream quota used
   |  rate limit  |   one unit per logical call (not per retry)
   |   bulkhead   |   one slot held across retries
   | total timeout|   deadline shared by all attempts
   |    retry     |
   |circuit breaker|  every attempt is counted
   |attempt timeout|
   +------+-------+
          v
     your function  ---- events ----> EventBus ----> metrics / OpenTelemetry
```

Details: [docs/architecture.md](docs/architecture.md).

## Installation

Not published yet. Install from a checkout:

```bash
pip install ./python                 # Python 3.10+, no runtime dependencies
pip install "./python[redis,httpx]"  # optional extras: redis, httpx, requests, otel

cd typescript && npm ci && npm run build && npm pack   # Node.js 18+, no runtime dependencies
npm install ./sanju-aiml-devguard-1.0.0.tgz
```

## Quickstart

**Python**

```python
from devguard import CircuitBreaker, Policy, Retry, RetryPolicy, TokenBucket

policy = Policy(
    retry=Retry(RetryPolicy(max_attempts=3, base_delay=0.1, max_delay=2.0)),
    circuit_breaker=CircuitBreaker("payments", failure_threshold=5, recovery_timeout=30),
    rate_limiter=TokenBucket(capacity=50, refill_rate=20),
    timeout=2.0,
)

balance = policy.call(get_balance, account_id)          # sync
balance = await policy.acall(aget_balance, account_id)  # async
```

**TypeScript**

```ts
import { CircuitBreaker, Policy, Retry, TokenBucket } from "@sanju-aiml/devguard";

const policy = new Policy<[string]>({
  retry: new Retry({ maxAttempts: 3, baseDelayMs: 100, maxDelayMs: 2000 }),
  circuitBreaker: new CircuitBreaker({ name: "payments", failureThreshold: 5, recoveryTimeoutMs: 30_000 }),
  rateLimiter: new TokenBucket(50, 20),
  timeoutMs: 2000,
});

const balance = await policy.execute(
  (signal, accountId) => fetch(`https://bank.example/balance/${accountId}`, { signal }).then((r) => r.json()),
  [accountId],
);
```

More: [docs/quickstart.md](docs/quickstart.md), [Python guide](docs/python.md), [TypeScript guide](docs/typescript.md).

## Feature comparison across languages

| Feature | Python | TypeScript |
|---|---|---|
| Retry (full jitter, deadlines, callbacks) | yes | yes |
| Circuit breaker | yes (thread- and asyncio-safe) | yes |
| Token / leaky bucket, fixed / sliding window (memory) | yes | yes |
| Redis rate limiters (atomic Lua) | yes | not yet ([roadmap](ROADMAP.md)) |
| Cache with single-flight | yes (threads + asyncio) | yes |
| Timeouts | asyncio cancellation; thread timeout that stops waiting | AbortSignal |
| Fingerprint, idempotency, single-flight | yes | yes |
| Bulkhead | `Bulkhead` (threads), `AsyncBulkhead` | `Bulkhead` |
| Event bus + bounded metrics | yes | yes |
| OpenTelemetry bridge | yes | not yet |
| Integrations | ASGI (FastAPI, Starlette), httpx, requests | Express, fetch, axios |

Intentional language differences are listed in [docs/architecture.md](docs/architecture.md#language-differences).
Both test suites replay the same fixture, [spec/conformance.json](spec/conformance.json).

## API examples

```python
from devguard import IdempotencyGuard, fingerprint

guard = IdempotencyGuard(ttl=24 * 3600)
fp = fingerprint("POST", "/charges", body, scope=user_id)
charge = guard.execute(request.headers["Idempotency-Key"], fp, lambda: create_charge(body))
```

```python
from devguard.integrations.asgi import DevGuardMiddleware
app.add_middleware(DevGuardMiddleware, limiter=TokenBucket(100, 50))   # FastAPI / Starlette
```

```ts
import { rateLimitMiddleware } from "@sanju-aiml/devguard/express";
app.use(rateLimitMiddleware({ limiter: new TokenBucket(100, 50) }));
```

Runnable demos that put an API under failures, slow upstreams and a traffic spike:
[examples/python/demo_api.py](examples/python/demo_api.py) and
[examples/typescript/demo-express.mjs](examples/typescript/demo-express.mjs).

## Testing

```bash
cd python && pip install -e ".[dev]" && pytest --cov && ruff check src tests && mypy
cd typescript && npm ci && npm run lint && npm run typecheck && npm run coverage
```

Results for this release are in [docs/test-report.md](docs/test-report.md).

## Benchmarks

Microbenchmarks of library overhead on a no-op function, measured on one machine
(4-vCPU Intel Xeon @ 2.10GHz, Linux; CPython 3.13.18 and Node.js 22.24.0).
Full method and tables: [docs/performance.md](docs/performance.md).

| Operation | Python median | TypeScript median |
|---|---|---|
| Retry, success path | 219 ns | 187 ns |
| Circuit breaker, closed | 1.0 µs | 122 ns |
| Token bucket acquire | 1.7 µs | 358 ns |
| Cache hit | 494 ns | 185 ns |

## Security

See [SECURITY.md](SECURITY.md) for how to report a vulnerability and
[docs/security-audit.md](docs/security-audit.md) for the review done for 1.0.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [docs/good-first-issues.md](docs/good-first-issues.md) and [docs/community.md](docs/community.md).
Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Roadmap

See [ROADMAP.md](ROADMAP.md).

## License

[MIT](LICENSE)
