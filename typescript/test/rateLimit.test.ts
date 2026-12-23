import { describe, expect, it } from "vitest";
import { ConfigurationError, EventBus, FakeClock, FixedWindow, LeakyBucket, MemoryStore, RateLimitExceeded, SlidingWindow, StorageError, TokenBucket, normalizeKey } from "../src/index.js";

describe("rate limiters", () => {
  it("token bucket burst and refill boundary", () => {
    const clock = new FakeClock();
    const tb = new TokenBucket(5, 1, { clock });
    for (let i = 0; i < 5; i++) expect(tb.acquire().allowed).toBe(true);
    const d = tb.acquire();
    expect(d.allowed).toBe(false);
    expect(d.retryAfterMs).toBeCloseTo(1000);
    clock.advance(999);
    expect(tb.acquire().allowed).toBe(false);
    clock.advance(1);
    expect(tb.acquire().allowed).toBe(true);
    clock.advance(1e9);
    expect(tb.acquire().remaining).toBe(4);
  });

  it("cost validation", () => {
    const tb = new TokenBucket(10, 2, { clock: new FakeClock() });
    expect(tb.acquire("k", 8).remaining).toBe(2);
    expect(() => tb.acquire("k", 11)).toThrow(ConfigurationError);
    expect(() => tb.acquire("k", 0)).toThrow(ConfigurationError);
  });

  it("leaky bucket", () => {
    const clock = new FakeClock();
    const lb = new LeakyBucket(3, 1, { clock });
    expect([1, 2, 3, 4].map(() => lb.acquire().allowed)).toEqual([true, true, true, false]);
    clock.advance(1000);
    expect(lb.acquire().allowed).toBe(true);
  });

  it("fixed window boundary", () => {
    const clock = new FakeClock(10_000);
    const fw = new FixedWindow(2, 10_000, { clock });
    fw.acquire();
    fw.acquire();
    expect(fw.acquire().retryAfterMs).toBe(10_000);
    clock.advance(9_999);
    expect(fw.acquire().allowed).toBe(false);
    clock.advance(1);
    expect(fw.acquire().allowed).toBe(true);
  });

  it("sliding window exact boundary and bounded memory", () => {
    const clock = new FakeClock();
    const store = new MemoryStore();
    const sw = new SlidingWindow(3, 10_000, { clock, store });
    sw.acquire();
    clock.advance(4000);
    sw.acquire();
    sw.acquire();
    expect(sw.acquire().retryAfterMs).toBe(6000);
    clock.advance(5999);
    expect(sw.acquire().allowed).toBe(false);
    clock.advance(1);
    expect(sw.acquire().allowed).toBe(true);
    for (let i = 0; i < 1000; i++) {
      sw.acquire();
      clock.advance(10);
    }
    expect((store.peek("default") as number[]).length).toBeLessThanOrEqual(3);
  });

  it("check throws; keys independent; store bounded", () => {
    const store = new MemoryStore(100);
    const tb = new TokenBucket(1, 1, { clock: new FakeClock(), store });
    tb.check("a");
    tb.check("b");
    expect(() => tb.check("a")).toThrow(RateLimitExceeded);
    for (let i = 0; i < 1000; i++) tb.acquire(`u${i}`);
    expect(store.size).toBe(100);
    expect(store.evictions).toBeGreaterThan(0);
  });

  it("normalizes long and control-character keys", () => {
    expect(normalizeKey("a".repeat(500))).toMatch(/^sha256:/);
    expect(normalizeKey("bad\nkey")).toMatch(/^sha256:/);
    expect(normalizeKey("ok")).toBe("ok");
  });

  it("wraps storage failures and emits rejections", () => {
    const broken = { update: () => { throw new Error("disk"); } };
    expect(() => new TokenBucket(1, 1, { store: broken }).acquire()).toThrow(StorageError);
    const bus = new EventBus();
    let n = 0;
    bus.subscribe("ratelimit.rejected", () => n++);
    const tb = new TokenBucket(1, 1, { clock: new FakeClock(), events: bus });
    tb.acquire();
    tb.acquire();
    expect(n).toBe(1);
  });

  it("tolerates clocks moving backwards", () => {
    const clock = new FakeClock(100_000);
    const tb = new TokenBucket(2, 1, { clock });
    tb.acquire();
    (clock as unknown as { current: number }).current = 50_000;
    expect(tb.acquire()).toMatchObject({ allowed: true, remaining: 0 });
  });

  it.each([
    () => new TokenBucket(0, 1), () => new TokenBucket(1, 0), () => new TokenBucket(1, Infinity), () => new LeakyBucket(1, -1),
    () => new FixedWindow(1, 0), () => new SlidingWindow(-1, 1), () => new TokenBucket(1.5, 1), () => new MemoryStore(0),
  ])("invalid config %#", (f) => {
    expect(f).toThrow(ConfigurationError);
  });
});

describe("bounded waiting (production audit #5)", () => {
  it("sleeps retryAfterMs then acquires", async () => {
    const clock = new FakeClock();
    const tb = new TokenBucket(1, 2, { clock });
    await tb.wait();
    expect((await tb.wait()).allowed).toBe(true);
    expect(clock.sleeps).toEqual([500]);
  });

  it("throws instead of waiting past timeoutMs", async () => {
    const clock = new FakeClock();
    const fw = new FixedWindow(1, 10_000, { clock });
    await fw.wait();
    await expect(fw.wait("default", 1, { timeoutMs: 5000 })).rejects.toBeInstanceOf(RateLimitExceeded);
    expect(clock.sleeps).toEqual([]);
    expect((await fw.wait("default", 1, { timeoutMs: 10_000 })).allowed).toBe(true);
    await expect(fw.wait("default", 1, { timeoutMs: -1 })).rejects.toBeInstanceOf(ConfigurationError);
    await expect(fw.wait("default", 1, { timeoutMs: Number.NaN })).rejects.toBeInstanceOf(ConfigurationError);
  });

  it("honours abort signals", async () => {
    const fw = new FixedWindow(1, 60_000);
    fw.acquire();
    const controller = new AbortController();
    const pending = fw.wait("default", 1, { signal: controller.signal });
    controller.abort(new Error("stop"));
    await expect(pending).rejects.toThrow("stop");
    await expect(fw.wait("default", 1, { signal: AbortSignal.abort(new Error("pre")) })).rejects.toThrow("pre");
  });
});
