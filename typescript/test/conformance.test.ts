import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { FakeClock, FixedWindow, LeakyBucket, Retry, SlidingWindow, TokenBucket, fingerprint, parseRetryAfter } from "../src/index.js";

interface Backoff { baseDelayMs: number; multiplier: number; maxDelayMs: number; attempts: number[]; expectedCapMs: number[] }
interface Step { atMs: number; allowed: boolean; remaining?: number; retryAfterMs?: number }
interface LimiterCase { name: string; algorithm: string; capacity: number; rate: number; limit: number; windowMs: number; steps: Step[] }
interface FpCase { method: string; path: string; body: string | null; scope: string; expected: string }
interface Spec { backoff: Backoff[]; limiters: LimiterCase[]; fingerprints: FpCase[]; retryAfter: { nowMs: number; cases: Array<{ value: string; expectedMs: number | null }> } }

const spec = JSON.parse(readFileSync(new URL("../../spec/conformance.json", import.meta.url), "utf8")) as Spec;

describe("cross-language conformance", () => {
  it.each(spec.backoff)("backoff %#", (c) => {
    const r = new Retry({ maxAttempts: 10, baseDelayMs: c.baseDelayMs, multiplier: c.multiplier, maxDelayMs: c.maxDelayMs });
    expect(c.attempts.map((a) => r.backoffCap(a))).toEqual(c.expectedCapMs);
  });

  it.each(spec.limiters)("$name", (c) => {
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
      if (step.remaining !== undefined) expect(d.remaining).toBe(step.remaining);
      if (step.retryAfterMs !== undefined) expect(d.retryAfterMs).toBeCloseTo(step.retryAfterMs, 6);
    }
  });

  it.each(spec.fingerprints)("fingerprint %#", (c) => {
    expect(fingerprint(c.method, c.path, c.body, { scope: c.scope })).toBe(c.expected);
  });

  it.each(spec.retryAfter.cases)("retry-after %j", (c) => {
    expect(parseRetryAfter(c.value, spec.retryAfter.nowMs) ?? null).toBe(c.expectedMs);
  });
});
