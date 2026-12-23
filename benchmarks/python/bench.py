"""Reproducible microbenchmarks for devguard (Python).

Usage: python benchmarks/python/bench.py [--quick] [--json out.json]

Each case runs a warm-up, then N timed batches; we report per-operation
median, p95 and p99 over batch means, plus throughput. Optional comparisons
with tenacity / pybreaker run only if those packages are installed. These are
microbenchmarks of library overhead on a no-op function, not application
benchmarks.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable

from devguard import (
    Cache,
    CircuitBreaker,
    EventBus,
    FixedWindow,
    InMemoryMetrics,
    MetricsRecorder,
    Policy,
    Retry,
    RetryPolicy,
    SingleFlight,
    SlidingWindow,
    TokenBucket,
    __version__,
)


def measure(fn: Callable[[], object], ops_per_batch: int, batches: int, warmup: int) -> dict[str, float]:
    for _ in range(warmup):
        fn()
    per_op_ns: list[float] = []
    for _ in range(batches):
        t0 = time.perf_counter_ns()
        for _ in range(ops_per_batch):
            fn()
        per_op_ns.append((time.perf_counter_ns() - t0) / ops_per_batch)
    per_op_ns.sort()
    q = statistics.quantiles(per_op_ns, n=100) if len(per_op_ns) >= 2 else per_op_ns * 99
    med = statistics.median(per_op_ns)
    return {"median_ns": med, "p95_ns": q[94], "p99_ns": q[98], "ops_per_sec": 1e9 / med}


def noop() -> int:
    return 1


def cases() -> dict[str, Callable[[], object]]:
    retry = Retry(RetryPolicy(max_attempts=3))
    cb = CircuitBreaker()
    tb = TokenBucket(10**9, 10**9)
    fw = FixedWindow(10**9, 1)
    sw = SlidingWindow(1000, 0.001)
    cache: Cache[int] = Cache(maxsize=1024)
    cache.set("hit", 1)
    miss_cache: Cache[int] = Cache(maxsize=1024)
    counter = iter(range(10**12))
    sf: SingleFlight[int] = SingleFlight()
    bus = EventBus()
    MetricsRecorder(bus, InMemoryMetrics())
    policy = Policy(retry=Retry(RetryPolicy(max_attempts=3)), circuit_breaker=CircuitBreaker(), timeout=5)
    out: dict[str, Callable[[], object]] = {
        "baseline_call": noop,
        "retry_success_path": lambda: retry.call(noop),
        "circuit_breaker_closed": lambda: cb.call(noop),
        "token_bucket_acquire": lambda: tb.acquire("k"),
        "fixed_window_acquire": lambda: fw.acquire("k"),
        "sliding_window_acquire": lambda: sw.acquire("k"),
        "cache_hit": lambda: cache.get("hit"),
        "cache_miss_set": lambda: miss_cache.set(f"k{next(counter)}", 1),
        "single_flight_uncontended": lambda: sf.do("k", noop),
        "event_bus_publish_with_recorder": lambda: bus.publish("x", "bench"),
        "policy_retry_breaker_timeout": lambda: policy.call(noop),
    }
    try:
        import tenacity

        t = tenacity.Retrying(stop=tenacity.stop_after_attempt(3), reraise=True)
        out["compare_tenacity_success_path"] = lambda: t(noop)
    except ImportError:
        print("tenacity not installed; skipping comparison")
    try:
        import pybreaker

        pb = pybreaker.CircuitBreaker()
        out["compare_pybreaker_closed"] = lambda: pb.call(noop)
    except ImportError:
        print("pybreaker not installed; skipping comparison")
    return out


def memory_under_load() -> dict[str, int]:
    tracemalloc.start()
    tb = TokenBucket(10, 1)
    cache: Cache[bytes] = Cache(maxsize=1000)
    for i in range(200_000):
        tb.acquire(f"user-{i}")
        cache.set(f"k{i}", b"x")
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "keys_touched": 200_000,
        "limiter_store_max_keys": 10_000,
        "cache_maxsize": 1000,
        "current_bytes": current,
        "peak_bytes": peak,
    }


async def async_policy(n: int) -> float:
    policy = Policy(retry=Retry(RetryPolicy(max_attempts=3)), circuit_breaker=CircuitBreaker())

    async def anoop() -> int:
        return 1

    for _ in range(1000):
        await policy.acall(anoop)
    t0 = time.perf_counter_ns()
    for _ in range(n):
        await policy.acall(anoop)
    return (time.perf_counter_ns() - t0) / n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    ops, batches, warmup = (2_000, 30, 2_000) if args.quick else (10_000, 60, 10_000)
    results = {name: measure(fn, ops, batches, warmup) for name, fn in cases().items()}
    report = {
        "devguard_version": __version__,
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "processor": platform.processor() or platform.machine(),
        "config": {"ops_per_batch": ops, "batches": batches, "warmup_ops": warmup},
        "results": results,
        "async_policy_per_call_ns": asyncio.run(async_policy(ops)),
        "memory": memory_under_load(),
    }
    print(f"{'case':40s} {'median ns':>10s} {'p95 ns':>10s} {'p99 ns':>10s} {'ops/s':>12s}")
    for name, r in results.items():
        cols = f"{r['median_ns']:10.0f} {r['p95_ns']:10.0f} {r['p99_ns']:10.0f} {r['ops_per_sec']:12.0f}"
        print(f"{name:40s} {cols}")
    print(f"async policy per call: {report['async_policy_per_call_ns']:.0f} ns")
    print(f"memory after 200k distinct keys: peak {report['memory']['peak_bytes'] / 1e6:.2f} MB")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(report, f, indent=2)


if __name__ == "__main__":
    main()
