// Demo: an Express API protected by DevGuard under failures, slow upstreams and a traffic spike.
// Requires express (installed as a dev dependency in typescript/). Build first: (cd typescript && npm run build)
import { createRequire } from "node:module";
import { Bulkhead, CircuitBreaker, EventBus, InMemoryMetrics, MetricsRecorder, Policy, Retry, TokenBucket } from "../../typescript/dist/esm/index.js";
import { rateLimitMiddleware } from "../../typescript/dist/esm/integrations/express.js";

const require = createRequire(new URL("../../typescript/package.json", import.meta.url));
const express = require("express");

let seed = 42;
const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
const bus = new EventBus();
const metrics = new InMemoryMetrics();
new MetricsRecorder(bus, metrics);

async function upstream(signal, item) {
  const roll = random();
  if (roll < 0.3) throw new Error("upstream 503");
  const ms = roll < 0.4 ? 200 : 5;
  await new Promise((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => { clearTimeout(t); reject(signal.reason); }, { once: true });
  });
  return { item, stock: 12 };
}

const outbound = new Policy({
  retry: new Retry({ maxAttempts: 3, baseDelayMs: 5, maxDelayMs: 20, events: bus, name: "inventory" }),
  circuitBreaker: new CircuitBreaker({ name: "inventory", failureThreshold: 8, recoveryTimeoutMs: 500, events: bus }),
  bulkhead: new Bulkhead(20, { maxQueue: 20, maxWaitMs: 500, events: bus }),
  attemptTimeoutMs: 50,
  timeoutMs: 300,
  fallback: (err) => ({ stock: null, degraded: true, reason: err?.name ?? "Error" }),
});

const app = express();
app.use(rateLimitMiddleware({ limiter: new TokenBucket(40, 100, { events: bus }), keyFn: () => "all-clients" }));
app.get("/inventory/:item", async (req, res) => res.json(await outbound.execute(upstream, [req.params.item])));

const server = app.listen(0, "127.0.0.1");
await new Promise((r) => server.once("listening", r));
const base = `http://127.0.0.1:${server.address().port}`;
const counts = {};
for (let wave = 0; wave < 3; wave++) {
  const responses = await Promise.all(Array.from({ length: 80 }, (_, i) => fetch(`${base}/inventory/sku-${i}`)));
  for (const r of responses) {
    const body = await r.json();
    const label = r.status === 200 && body.degraded ? "200 (fallback)" : String(r.status);
    counts[label] = (counts[label] ?? 0) + 1;
  }
  await new Promise((r) => setTimeout(r, 300));
}
server.close();
console.log("responses:", counts);
console.log("circuit:", outbound.health().circuit);
console.log("events counted:", metrics.seriesCount(), "series");
