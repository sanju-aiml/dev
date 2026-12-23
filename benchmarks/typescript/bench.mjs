// Reproducible microbenchmarks for @sanju-aiml/devguard (build first: npm run build in typescript/).
// Usage: node --expose-gc benchmarks/typescript/bench.mjs [--quick] [--json out.json]
import { writeFileSync } from "node:fs";
import os from "node:os";
import {
  Cache, CircuitBreaker, EventBus, FixedWindow, InMemoryMetrics, MetricsRecorder, Policy, Retry, SingleFlight,
  SlidingWindow, TokenBucket, VERSION,
} from "../../typescript/dist/esm/index.js";

const quick = process.argv.includes("--quick");
const jsonOut = process.argv[process.argv.indexOf("--json") + 1];
const [OPS, BATCHES, WARMUP] = quick ? [2000, 30, 2000] : [10000, 60, 10000];

function q(sorted, p) {
  return sorted[Math.min(sorted.length - 1, Math.floor((p / 100) * sorted.length))];
}

async function measure(fn) {
  for (let i = 0; i < WARMUP; i++) await fn();
  const perOp = [];
  for (let b = 0; b < BATCHES; b++) {
    const t0 = process.hrtime.bigint();
    for (let i = 0; i < OPS; i++) await fn();
    perOp.push(Number(process.hrtime.bigint() - t0) / OPS);
  }
  perOp.sort((a, b) => a - b);
  const median = q(perOp, 50);
  return { median_ns: median, p95_ns: q(perOp, 95), p99_ns: q(perOp, 99), ops_per_sec: 1e9 / median };
}

const noop = async () => 1;
const retry = new Retry({ maxAttempts: 3 });
const cb = new CircuitBreaker();
const tb = new TokenBucket(1e9, 1e9);
const fw = new FixedWindow(1e9, 1000);
const sw = new SlidingWindow(1000, 1);
const cache = new Cache({ maxSize: 1024 });
cache.set("hit", 1);
const missCache = new Cache({ maxSize: 1024 });
let n = 0;
const sf = new SingleFlight();
const bus = new EventBus();
new MetricsRecorder(bus, new InMemoryMetrics());
const policy = new Policy({ retry: new Retry({ maxAttempts: 3 }), circuitBreaker: new CircuitBreaker(), timeoutMs: 5000 });
const policyNoTimeout = new Policy({ retry: new Retry({ maxAttempts: 3 }), circuitBreaker: new CircuitBreaker() });

const cases = {
  baseline_async_call: noop,
  retry_success_path: () => retry.execute(noop),
  circuit_breaker_closed: () => cb.execute(noop),
  token_bucket_acquire: () => tb.acquire("k"),
  fixed_window_acquire: () => fw.acquire("k"),
  sliding_window_acquire: () => sw.acquire("k"),
  cache_hit: () => cache.get("hit"),
  cache_miss_set: () => missCache.set(`k${n++}`, 1),
  single_flight_uncontended: () => sf.do("k", noop),
  event_bus_publish_with_recorder: () => bus.publish("x", "bench"),
  policy_retry_breaker: () => policyNoTimeout.execute(noop, []),
  policy_retry_breaker_timeout: () => policy.execute(noop, []),
};

const results = {};
for (const [name, fn] of Object.entries(cases)) results[name] = await measure(fn);

globalThis.gc?.();
const before = process.memoryUsage().heapUsed;
const memTb = new TokenBucket(10, 1);
const memCache = new Cache({ maxSize: 1000 });
for (let i = 0; i < 200_000; i++) {
  memTb.acquire(`user-${i}`);
  memCache.set(`k${i}`, "x");
}
globalThis.gc?.();
const after = process.memoryUsage().heapUsed;

const report = {
  devguard_version: VERSION,
  node: process.version,
  platform: `${os.platform()} ${os.release()} ${os.arch()}`,
  cpu: os.cpus()[0]?.model,
  cpus: os.cpus().length,
  config: { ops_per_batch: OPS, batches: BATCHES, warmup_ops: WARMUP },
  results,
  memory: { keys_touched: 200_000, limiter_store_max_keys: 10_000, cache_maxsize: 1000, heap_growth_bytes: after - before, gc_exposed: typeof globalThis.gc === "function" },
};
console.log("case".padEnd(36), "median ns".padStart(10), "p95 ns".padStart(10), "p99 ns".padStart(10), "ops/s".padStart(12));
for (const [k, r] of Object.entries(results)) {
  console.log(k.padEnd(36), r.median_ns.toFixed(0).padStart(10), r.p95_ns.toFixed(0).padStart(10), r.p99_ns.toFixed(0).padStart(10), r.ops_per_sec.toFixed(0).padStart(12));
}
console.log(`heap growth after 200k distinct keys: ${(report.memory.heap_growth_bytes / 1e6).toFixed(2)} MB`);
if (jsonOut && !jsonOut.startsWith("--")) writeFileSync(jsonOut, JSON.stringify(report, null, 2));
