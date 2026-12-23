import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import * as dg from "../src/index.js";

const EXPECTED = [
  "Bulkhead", "BulkheadFull", "Cache", "CircuitBreaker", "CircuitOpenError", "ConfigurationError", "DEFAULT_BUCKETS", "Deadline",
  "DeadlineExceeded", "DevGuardError", "EventBus", "FakeClock", "FixedWindow", "IdempotencyConflict", "IdempotencyGuard",
  "IdempotencyInProgress", "InMemoryMetrics", "LeakyBucket", "MemoryIdempotencyStore", "MemoryStore", "MetricsRecorder", "Policy",
  "RateLimitExceeded", "RateLimiter", "Retry", "RetryError", "SENSITIVE_HEADERS", "SYSTEM_CLOCK", "SingleFlight", "SlidingWindow",
  "StorageError", "SystemClock", "TokenBucket", "VERSION", "anySignal", "fingerprint", "isAbortError", "makeEvent", "makeKey",
  "normalizeKey", "parseRetryAfter", "retryAfterHint", "validateIdempotencyKey", "withTimeout",
].sort();

describe("public API", () => {
  it("exports exactly the documented runtime names", () => {
    expect(Object.keys(dg).sort()).toEqual(EXPECTED);
  });

  it("errors share a base and carry names", () => {
    for (const E of [dg.RetryError, dg.CircuitOpenError, dg.RateLimitExceeded, dg.DeadlineExceeded, dg.BulkheadFull, dg.StorageError]) {
      expect(E.prototype).toBeInstanceOf(dg.DevGuardError);
    }
    expect(new dg.DeadlineExceeded("x").name).toBe("DeadlineExceeded");
    expect(dg.VERSION).toBe("1.0.0");
    const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8")) as { version: string };
    expect(dg.VERSION).toBe(pkg.version);
  });

  it("system clock sleeps and aborts", async () => {
    const c = new dg.SystemClock();
    const t = c.now();
    await c.sleep(5);
    expect(c.now() - t).toBeGreaterThanOrEqual(4);
    const ac = new AbortController();
    const p = c.sleep(10_000, ac.signal);
    ac.abort(new Error("stop"));
    await expect(p).rejects.toThrow("stop");
    const pre = new AbortController();
    pre.abort();
    await expect(c.sleep(1, pre.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(() => new dg.FakeClock().advance(-1)).toThrow(RangeError);
  });
});
