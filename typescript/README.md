# @sanju-aiml/devguard

Reliability primitives for Node.js 18+ and TypeScript: retry with full jitter, circuit breaker,
token/leaky bucket and fixed/sliding window rate limiting, TTL/LRU cache with single-flight,
AbortSignal-based timeouts, request fingerprints, idempotency, bulkheads, an event bus with
bounded metrics, and a composable `Policy`. Zero runtime dependencies.

```bash
npm install @sanju-aiml/devguard
```

```ts
import { CircuitBreaker, Policy, Retry } from "@sanju-aiml/devguard";

const policy = new Policy({
  retry: new Retry({ maxAttempts: 3, baseDelayMs: 100 }),
  circuitBreaker: new CircuitBreaker({ name: "payments", failureThreshold: 5, recoveryTimeoutMs: 30_000 }),
  timeoutMs: 2_000,
});
const balance = await policy.execute((signal) => fetch(url, { signal }).then((r) => r.json()), []);
```

Full documentation: https://github.com/sanju-aiml/devguard
