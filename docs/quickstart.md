# Quickstart

## Python

```bash
pip install ./python   # from a checkout until the package is published
```

```python
from devguard import CircuitBreaker, Policy, Retry, RetryPolicy

def fetch_price(sku: str) -> float: ...

policy = Policy(
    retry=Retry(RetryPolicy(max_attempts=4, base_delay=0.05, max_delay=1.0)),
    circuit_breaker=CircuitBreaker("prices", failure_threshold=5, recovery_timeout=10),
    timeout=2.0,
)
price = policy.call(fetch_price, "sku-123")
```

Run the full example: `python examples/python/quickstart.py`.

## TypeScript

```bash
cd typescript && npm ci && npm run build
```

```ts
import { CircuitBreaker, Policy, Retry } from "@sanju-aiml/devguard";

const policy = new Policy<[string]>({
  retry: new Retry({ maxAttempts: 4, baseDelayMs: 50, maxDelayMs: 1000 }),
  circuitBreaker: new CircuitBreaker({ name: "prices", failureThreshold: 5, recoveryTimeoutMs: 10_000 }),
  timeoutMs: 2000,
});
const price = await policy.execute((signal, sku) => fetchPrice(sku, { signal }), ["sku-123"]);
```

Always forward the `signal` your function receives to I/O (fetch, axios, database drivers);
that is how timeouts cancel work.

Run the full example: `node examples/typescript/quickstart.mjs`.

## Next steps

- [Python guide](python.md) and [TypeScript guide](typescript.md)
- [Integrations](integrations.md): FastAPI/Starlette, httpx, requests, Express, fetch, axios
- [Architecture](architecture.md): execution order and guarantees
