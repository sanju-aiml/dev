# devguard-toolkit

Reliability primitives for Python 3.10+: retry with full jitter, circuit breaker,
token/leaky bucket and fixed/sliding window rate limiting (in-memory or Redis),
TTL/LRU cache with single-flight, deadlines and timeouts, request fingerprints,
idempotency, bulkheads, an event bus with bounded metrics, and a composable `Policy`.

```bash
pip install devguard-toolkit
```

```python
from devguard import CircuitBreaker, Policy, Retry, RetryPolicy

policy = Policy(
    retry=Retry(RetryPolicy(max_attempts=3, base_delay=0.1)),
    circuit_breaker=CircuitBreaker("payments", failure_threshold=5, recovery_timeout=30),
    timeout=2.0,
)
result = policy.call(fetch_balance, account_id)
```

Full documentation: https://github.com/sanju-aiml/devguard
