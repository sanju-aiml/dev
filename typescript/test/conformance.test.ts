import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { FakeClock, FixedWindow, LeakyBucket, Retry, SlidingWindow, TokenBucket, fingerprint } from "../src/index.js";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const spec: any = JSON.parse(readFileSync(new URL("../../spec/conformance.json", import.meta.url), "utf8"));

describe("cross-language conformance", () => {
  it.each(spec.backoff)("backoff %#", (c: { baseDelayMs: number; multiplier: number; maxDelayMs: number; attempts: number[]; expectedCapMs: number[] }) => {
    const r = new Retry({ maxAttempts: 10, baseDelayMs: c.baseDelayMs, multiplier: c.multiplier, maxDelayMs: c.maxDelayMs });
    expect(c.attempts.map((a) => r.backoffCap(a))).toEqual(c.expectedCapMs);
  });

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  it.each(spec.limiters)("$name", (c: any) => {
    const clock = new FakeClock(0);
    const limiter =
      c.algorithm === "token_bucket" ? new TokenBucket(c.capacity, c.rate, { clock })
      : c.algorithm === "leaky_bucket" ? new LeakyBucket(c.capacity, c.rate, { clock })
      : c.algorithm === "fixed_window" ? new FixedWindow(c.limit, c.windowMs, { clock })
      : new SlidingWindow(c.limit, c.windowMs, { clock });
    for (const step of c.steps) {
      (clock as unknown as { current: number }).current = step.atMs;
      const d = limiter.acquire();
      expect(d.allowed, JSON.stringify(step)).toBe(step.allowed);
      if ("remaining" in step) expect(d.remaining).toBe(step.remaining);
      if ("retryAfterMs" in step) expect(d.retryAfterMs).toBeCloseTo(step.retryAfterMs, 6);
    }
  });

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  it.each(spec.fingerprints)("fingerprint %#", (c: any) => {
    expect(fingerprint(c.method, c.path, c.body, { scope: c.scope })).toBe(c.expected);
  });
});
