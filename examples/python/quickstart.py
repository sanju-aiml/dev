"""Quickstart: protect a flaky dependency with retry, a circuit breaker and a timeout."""

import random

from devguard import CircuitBreaker, Policy, Retry, RetryPolicy

random.seed(7)
calls = {"n": 0}


def fetch_price(sku: str) -> float:
    calls["n"] += 1
    if random.random() < 0.5:
        raise ConnectionError("upstream reset the connection")
    return 9.99


policy = Policy(
    retry=Retry(RetryPolicy(max_attempts=4, base_delay=0.01, max_delay=0.05)),
    circuit_breaker=CircuitBreaker("prices", failure_threshold=5, recovery_timeout=1.0),
    timeout=2.0,
)

price = policy.call(fetch_price, "sku-123")
print(f"price={price} after {calls['n']} attempt(s); health={policy.health()}")
