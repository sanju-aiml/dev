import { describe, expect, it } from "vitest";
import { Bulkhead, Cache, CircuitBreaker, CircuitOpenError, ConfigurationError, DeadlineExceeded, FakeClock, Policy, RateLimitExceeded, Retry, RetryError, TokenBucket } from "../src/index.js";
import { flaky, seq } from "./helpers.js";

const fastRetry = (n: number, clock = new FakeClock()) => new Retry({ maxAttempts: n, clock, random: seq(0) });

describe("Policy", () => {
  it("retry + breaker counts each attempt; open breaker stops retries", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 3, clock });
    const { fn, state } = flaky(99);
    await expect(new Policy({ retry: fastRetry(3, clock), circuitBreaker: cb }).execute(fn, [])).rejects.toBeInstanceOf(RetryError);
    expect(state.calls).toBe(3);
    expect(cb.state).toBe("open");
    const cb2 = new CircuitBreaker({ failureThreshold: 1, clock });
    const r = new Retry({ maxAttempts: 5, clock, random: seq(0), retryIf: (e) => !(e instanceof CircuitOpenError) });
    const f2 = flaky(99);
    await expect(new Policy({ retry: r, circuitBreaker: cb2 }).execute(f2.fn, [])).rejects.toBeInstanceOf(CircuitOpenError);
    expect(f2.state.calls).toBe(1);
  });

  it("rate limit consumed once per logical call, keyed by args", async () => {
    const clock = new FakeClock();
    const p = new Policy<[string]>({ retry: fastRetry(3, clock), rateLimiter: new TokenBucket(1, 0.001, { clock }), rateLimitKey: (u) => u });
    const { fn } = flaky(2);
    expect(await p.execute(fn, ["a"])).toBe(3);
    expect(await p.execute(async () => 1, ["b"])).toBe(1);
    await expect(p.execute(async () => 1, ["a"])).rejects.toBeInstanceOf(RateLimitExceeded);
  });

  it("cache requires a key fn; hits skip downstream and are scoped per user", async () => {
    expect(() => new Policy({ cache: new Cache() })).toThrow(ConfigurationError);
    const clock = new FakeClock();
    const calls: string[] = [];
    const p = new Policy<[string]>({ cache: new Cache({ clock }), cacheKey: (u) => `profile:${u}`, rateLimiter: new TokenBucket(2, 0.001, { clock }) });
    const profile = async (_s: AbortSignal | undefined, u: string) => {
      calls.push(u);
      return `p-${u}`;
    };
    expect(await p.execute(profile, ["alice"])).toBe("p-alice");
    for (let i = 0; i < 5; i++) expect(await p.execute(profile, ["alice"])).toBe("p-alice");
    expect(await p.execute(profile, ["bob"])).toBe("p-bob");
    expect(calls).toEqual(["alice", "bob"]);
  });

  it("fallback, but never for aborts", async () => {
    const p = new Policy({ fallback: (e) => `fb:${(e as Error).message}` });
    expect(await p.execute(async () => { throw new Error("x"); }, [])).toBe("fb:x");
    await expect(p.execute(async () => { throw new DOMException("a", "AbortError"); }, [])).rejects.toMatchObject({ name: "AbortError" });
  });

  it("attempt timeout is retried; total timeout aborts", async () => {
    let n = 0;
    const p = new Policy({ retry: new Retry({ maxAttempts: 2, baseDelayMs: 0, maxDelayMs: 0 }), attemptTimeoutMs: 20 });
    const sometimesSlow = async (signal: AbortSignal | undefined) => {
      if (++n === 1) await new Promise((r, j) => signal?.addEventListener("abort", () => j(signal.reason)));
      return "fast";
    };
    expect(await p.execute(sometimesSlow, [])).toBe("fast");
    await expect(new Policy({ timeoutMs: 20 }).execute(() => new Promise(() => undefined), [])).rejects.toBeInstanceOf(DeadlineExceeded);
  });

  it("total timeout stops retrying via deadline", async () => {
    const r = new Retry({ maxAttempts: 50, baseDelayMs: 30, maxDelayMs: 30, jitter: "none" });
    const { fn, state } = flaky(99);
    await expect(new Policy({ retry: r, timeoutMs: 100 }).execute(fn, [])).rejects.toBeInstanceOf(DeadlineExceeded);
    expect(state.calls).toBeLessThan(6);
  });

  it("bulkhead and health", async () => {
    const p = new Policy({ bulkhead: new Bulkhead(1), circuitBreaker: new CircuitBreaker(), cache: new Cache(), cacheKey: () => "k" });
    expect(await p.execute(async () => 1, [])).toBe(1);
    expect(p.health()).toMatchObject({ circuit: "closed", bulkheadActive: 0, cache: { size: 1 } });
  });

  it.each([{ timeoutMs: 0 }, { attemptTimeoutMs: -1 }, { timeoutMs: 10, attemptTimeoutMs: 20 }])("invalid %o", (o) => {
    expect(() => new Policy(o)).toThrow(ConfigurationError);
  });
});
