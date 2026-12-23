# Performance

These are **microbenchmarks of library overhead**: each case wraps a function that does
nothing, so the numbers show what DevGuard itself costs per call. They are not
application benchmarks and say nothing about end-to-end latency of a real service, where
network I/O dominates. No application-level benchmark has been run yet.

## Environment

| | Python run | TypeScript run |
|---|---|---|
| Runtime | CPython 3.13.18 | Node.js v22.24.0 |
| DevGuard | 1.0.0 | 1.0.0 |
| Platform | Linux-6.18.44-fc-v4990-x86_64-with-glibc2.39 | linux 6.18.44-fc-v4990 x64 |
| CPU | Intel(R) Xeon(R) Processor @ 2.10GHz (4 vCPU, shared cloud VM) | same machine |
| Date | 2026-12-22 | 2026-12-22 |

## Method

- Warm-up: 10,000 calls per case before timing.
- Timing: 60 batches of 10,000 calls; each batch mean is one sample.
- Reported: median, p95 and p99 **of batch means** (per-call latency percentiles would need
  a different harness), and throughput = 1 / median.
- Single thread / single event loop, no contention.
- Comparisons with `tenacity` 9.2.1 and `pybreaker` 1.4.1 run in the same process with equivalent
  settings (3 attempts, success path; closed breaker). Only the success path is compared,
  because backoff sleeps would dominate any failure-path measurement.
- The TypeScript policy cases include `Promise` overhead; `policy_retry_breaker_timeout`
  also allocates an `AbortController` and a timer per call.

Reproduce:

```bash
python benchmarks/python/bench.py --json bench-python.json
(cd typescript && npm ci && npm run build) && node --expose-gc benchmarks/typescript/bench.mjs --json bench-typescript.json
```

Numbers vary between machines and runs; compare relative values on your own hardware.

## Python results

| Case | Median | p95 | p99 | Ops/s |
|---|---:|---:|---:|---:|
| `baseline_call` | 24 ns | 29 ns | 32 ns | 42,033,320 |
| `retry_success_path` | 219 ns | 276 ns | 282 ns | 4,559,691 |
| `circuit_breaker_closed` | 1044 ns | 1309 ns | 1804 ns | 957,858 |
| `token_bucket_acquire` | 1731 ns | 2369 ns | 2411 ns | 577,777 |
| `fixed_window_acquire` | 1756 ns | 2495 ns | 3146 ns | 569,586 |
| `sliding_window_acquire` | 2031 ns | 2538 ns | 3119 ns | 492,475 |
| `cache_hit` | 494 ns | 509 ns | 513 ns | 2,023,543 |
| `cache_miss_set` | 1006 ns | 1438 ns | 3762 ns | 993,786 |
| `single_flight_uncontended` | 1420 ns | 2141 ns | 3048 ns | 704,080 |
| `event_bus_publish_with_recorder` | 2120 ns | 2477 ns | 2755 ns | 471,754 |
| `policy_retry_breaker_timeout` | 4178 ns | 5366 ns | 5540 ns | 239,378 |
| `compare_tenacity_success_path` | 9905 ns | 13853 ns | 15519 ns | 100,960 |
| `compare_pybreaker_closed` | 1582 ns | 2041 ns | 2328 ns | 632,074 |

Async `Policy.acall` with retry + breaker: 3565 ns per call (median of one run).

Observations from this run:
- DevGuard's retry success path (219 ns) measured faster than tenacity's
  (9905 ns) for this specific workload. tenacity offers features
  DevGuard does not (wait/stop combinators, statistics); this is not a general ranking.
- DevGuard's closed circuit breaker (1044 ns) measured faster than pybreaker
  (1582 ns) here. Both take a lock per call.
- Rate limiter acquires cost 1.7-2.0 µs, mostly lock and key normalization overhead.

## TypeScript results

| Case | Median | p95 | p99 | Ops/s |
|---|---:|---:|---:|---:|
| `baseline_async_call` | 51 ns | 108 ns | 217 ns | 19,458,849 |
| `retry_success_path` | 187 ns | 253 ns | 304 ns | 5,352,586 |
| `circuit_breaker_closed` | 122 ns | 161 ns | 198 ns | 8,218,689 |
| `token_bucket_acquire` | 358 ns | 701 ns | 1010 ns | 2,790,947 |
| `fixed_window_acquire` | 311 ns | 771 ns | 888 ns | 3,218,510 |
| `sliding_window_acquire` | 299 ns | 697 ns | 840 ns | 3,343,135 |
| `cache_hit` | 185 ns | 492 ns | 778 ns | 5,413,825 |
| `cache_miss_set` | 661 ns | 1446 ns | 1520 ns | 1,513,632 |
| `single_flight_uncontended` | 339 ns | 845 ns | 937 ns | 2,949,559 |
| `event_bus_publish_with_recorder` | 1003 ns | 4106 ns | 4502 ns | 996,783 |
| `policy_retry_breaker` | 922 ns | 1129 ns | 1209 ns | 1,084,989 |
| `policy_retry_breaker_timeout` | 2744 ns | 3528 ns | 3547 ns | 364,459 |

## Memory under load

Each run touches 200,000 distinct keys on a `TokenBucket` (store cap 10,000 keys) and a
`Cache` (cap 1,000 entries).

- Python: peak traced allocation 3.57 MB (`tracemalloc`); memory is bounded by the caps.
- Node.js: heap change after forced GC -0.05 MB, i.e. no measurable growth
  beyond the bounded stores.

Unit tests also assert the bounds directly (`test_store_bounded_lru`, `test_memory_stays_bounded`,
`bounded memory` in the TypeScript suite).
