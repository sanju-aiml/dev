import { describe, expect, it } from "vitest";
import { ConfigurationError, Deadline, DeadlineExceeded, EventBus, FakeClock, Retry, RetryError } from "../src/index.js";
import { flaky, seq } from "./helpers.js";

describe("Retry", () => {
  it("succeeds after failures with capped exponential backoff", async () => {
    const clock = new FakeClock();
    const { fn, state } = flaky(4);
    const r = new Retry({ maxAttempts: 5, baseDelayMs: 100, maxDelayMs: 300, jitter: "none", clock });
    expect(await r.execute(fn)).toBe(5);
    expect(state.calls).toBe(5);
    expect(clock.sleeps).toEqual([100, 200, 300, 300]);
  });

  it("applies full jitter from the injected random source", async () => {
    const clock = new FakeClock();
    await new Retry({ maxAttempts: 3, baseDelayMs: 100, clock, random: seq(0.5, 0.25) }).execute(flaky(2).fn);
    expect(clock.sleeps).toEqual([50, 50]);
  });

  it("throws RetryError with cause after exhaustion", async () => {
    const { fn, state } = flaky(99);
    const err = await new Retry({ maxAttempts: 3, clock: new FakeClock(), random: seq(0) }).execute(fn).catch((e) => e);
    expect(err).toBeInstanceOf(RetryError);
    expect(err.attempts).toBe(3);
    expect(err.cause).toBeInstanceOf(Error);
    expect(state.calls).toBe(3);
  });

  it("propagates non-retryable errors unchanged", async () => {
    const { fn, state } = flaky(5, () => new TypeError("bad"));
    const r = new Retry({ retryIf: (e) => !(e instanceof TypeError), clock: new FakeClock() });
    await expect(r.execute(fn)).rejects.toBeInstanceOf(TypeError);
    expect(state.calls).toBe(1);
  });

  it("never retries abort errors and stops when the signal aborts during backoff", async () => {
    const { fn, state } = flaky(5, () => new DOMException("aborted", "AbortError"));
    await expect(new Retry({ clock: new FakeClock() }).execute(fn)).rejects.toMatchObject({ name: "AbortError" });
    expect(state.calls).toBe(1);

    const ac = new AbortController();
    const slow = flaky(99);
    const p = new Retry({ maxAttempts: 5, baseDelayMs: 10_000, maxDelayMs: 10_000, jitter: "none" }).execute(slow.fn, { signal: ac.signal });
    await new Promise((r) => setTimeout(r, 5));
    ac.abort(new Error("stop"));
    await expect(p).rejects.toThrow("stop");
    expect(slow.state.calls).toBe(1);
  });

  it("honours maxTotalDelayMs and deadlines", async () => {
    const clock = new FakeClock();
    const a = flaky(99);
    await expect(new Retry({ maxAttempts: 10, baseDelayMs: 1000, maxDelayMs: 100000, jitter: "none", maxTotalDelayMs: 3500, clock }).execute(a.fn)).rejects.toBeInstanceOf(RetryError);
    expect(a.state.calls).toBe(3);

    const clock2 = new FakeClock();
    const b = flaky(99);
    const deadline = Deadline.after(2500, clock2);
    await expect(new Retry({ maxAttempts: 10, baseDelayMs: 1000, maxDelayMs: 100000, jitter: "none", clock: clock2 }).execute(b.fn, { deadline })).rejects.toBeInstanceOf(DeadlineExceeded);
    expect(clock2.sleeps.reduce((x, y) => x + y, 0)).toBeLessThanOrEqual(2500);
  });

  it("reports attempt metadata and events", async () => {
    const seen: number[] = [];
    const bus = new EventBus();
    const types: string[] = [];
    bus.subscribe("*", (e) => types.push(e.type));
    await new Retry({ maxAttempts: 3, clock: new FakeClock(), random: seq(0), onRetry: (i) => seen.push(i.attempt), events: bus }).execute(flaky(2).fn);
    expect(seen).toEqual([1, 2]);
    expect(types).toEqual(["retry.attempt_failed", "retry.attempt_failed", "retry.succeeded"]);
  });

  it("wraps functions", async () => {
    const r = new Retry({ clock: new FakeClock() });
    const add = r.wrap(async (a: number, b: number) => a + b);
    expect(await add(1, 2)).toBe(3);
  });

  it.each([
    { maxAttempts: 0 }, { maxAttempts: 101 }, { maxAttempts: 1.5 }, { baseDelayMs: -1 }, { baseDelayMs: 10, maxDelayMs: 1 },
    { multiplier: 0.5 }, { jitter: "half" as "full" }, { maxTotalDelayMs: -1 },
  ])("rejects invalid config %o", (o) => {
    expect(() => new Retry(o)).toThrow(ConfigurationError);
  });

  it("rejects a bad random source and does not overflow", async () => {
    await expect(new Retry({ maxAttempts: 2, random: () => 5, clock: new FakeClock() }).execute(flaky(1).fn)).rejects.toBeInstanceOf(ConfigurationError);
    expect(new Retry({ maxAttempts: 100, baseDelayMs: 1, maxDelayMs: 5, multiplier: 10 }).backoffCap(99)).toBe(5);
  });
});
