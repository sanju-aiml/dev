"""Demo: an ASGI API protected by DevGuard under failures, slow responses and a traffic spike.

Runs entirely in-process (no server or network needed):

    python examples/python/demo_api.py

The handler calls a simulated upstream that fails 30% of the time and is
sometimes slow. DevGuard adds inbound rate limiting (429), a bulkhead (503),
and an outbound policy (attempt timeout, retry with jitter, circuit breaker,
fallback). The script fires a burst of requests and prints what happened.
"""

from __future__ import annotations

import asyncio
import collections
import json
import random

from devguard import (
    AsyncBulkhead, CircuitBreaker, EventBus, Fallback, InMemoryMetrics, MetricsRecorder, Policy, Retry,
    RetryPolicy, TokenBucket,
)
from devguard.integrations.asgi import DevGuardMiddleware

rng = random.Random(42)
bus = EventBus()
metrics = InMemoryMetrics()
MetricsRecorder(bus, metrics)


async def upstream_inventory(item: str) -> dict[str, object]:
    roll = rng.random()
    if roll < 0.3:
        raise ConnectionError("upstream 503")
    if roll < 0.4:
        await asyncio.sleep(0.2)  # slow response; attempt timeout is 50 ms
    await asyncio.sleep(0.005)
    return {"item": item, "stock": 12}


outbound = Policy(
    retry=Retry(RetryPolicy(max_attempts=3, base_delay=0.005, max_delay=0.02), events=bus, name="inventory"),
    circuit_breaker=CircuitBreaker("inventory", failure_threshold=20, recovery_timeout=0.2, events=bus),
    attempt_timeout=0.05,
    timeout=0.3,
    fallback=Fallback(lambda exc: {"stock": None, "degraded": True, "reason": type(exc).__name__}),
)


async def app(scope, receive, send):
    item = scope["path"].rsplit("/", 1)[-1]
    body = await outbound.acall(upstream_inventory, item)
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": json.dumps(body).encode()})


protected = DevGuardMiddleware(
    app,
    limiter=TokenBucket(capacity=40, refill_rate=100, events=bus),
    key_func=lambda scope: "all-clients",
    bulkhead=AsyncBulkhead(20, max_queue=20, max_wait=0.5, events=bus),
)


async def request(path: str) -> tuple[int, dict[str, object]]:
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        sent.append(message)

    await protected({"type": "http", "path": path, "client": ("10.0.0.1", 1), "method": "GET", "headers": []},
                    receive, send)
    return sent[0]["status"], json.loads(sent[1]["body"])


async def main() -> None:
    statuses: collections.Counter[str] = collections.Counter()
    for wave in range(3):
        results = await asyncio.gather(*(request(f"/inventory/sku-{i}") for i in range(80)))
        for status, body in results:
            label = str(status)
            if status == 200 and body.get("degraded"):
                label = "200 (fallback)"
            statuses[label] += 1
        await asyncio.sleep(0.3)
    print("responses:", dict(statuses))
    print("circuit:", outbound.health()["circuit"])
    for name, value in sorted(metrics.snapshot()["counters"].items()):
        print(f"  {name}: {value:.0f}")


if __name__ == "__main__":
    asyncio.run(main())
