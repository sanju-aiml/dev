import { describe, expect, it } from "vitest";
import { ConfigurationError, Deadline, DeadlineExceeded, FakeClock, anySignal, withTimeout } from "../src/index.js";

describe("timeouts", () => {
  it("deadline basics", () => {
    const clock = new FakeClock();
    const d = Deadline.after(5000, clock);
    expect(d.remaining()).toBe(5000);
    expect(d.shorten(10_000)).toBe(d);
    expect(d.shorten(1000).remaining()).toBe(1000);
    clock.advance(5000);
    expect(d.expired()).toBe(true);
    expect(() => d.check()).toThrow(DeadlineExceeded);
    for (const bad of [0, -1, NaN, Infinity]) expect(() => Deadline.after(bad)).toThrow(ConfigurationError);
  });

  it("aborts the signal and rejects on timeout, with cleanup", async () => {
    let cleaned = false;
    let sawAbort = false;
    const err = await withTimeout(
      (signal) =>
        new Promise((_, reject) => {
          signal.addEventListener("abort", () => {
            sawAbort = true;
            cleaned = true;
            reject(signal.reason);
          });
        }),
      20,
    ).catch((e) => e);
    expect(err).toBeInstanceOf(DeadlineExceeded);
    expect(sawAbort && cleaned).toBe(true);
  });

  it("rejects even when the function ignores the signal", async () => {
    await expect(withTimeout(() => new Promise((r) => setTimeout(r, 200)), 10)).rejects.toBeInstanceOf(DeadlineExceeded);
  });

  it("returns values and honours a parent signal", async () => {
    expect(await withTimeout(async () => 3, 1000)).toBe(3);
    const ac = new AbortController();
    const p = withTimeout(() => new Promise(() => undefined), 10_000, { signal: ac.signal });
    ac.abort(new Error("parent"));
    await expect(p).rejects.toThrow("parent");
    const pre = new AbortController();
    pre.abort(new Error("already"));
    await expect(withTimeout(async () => 1, 100, { signal: pre.signal })).rejects.toThrow("already");
  });

  it("anySignal combines and disposes", () => {
    const a = new AbortController();
    const b = new AbortController();
    const { signal, dispose } = anySignal([a.signal, undefined, b.signal]);
    b.abort("b");
    expect(signal.aborted && signal.reason).toBe("b");
    dispose();
    const pre = new AbortController();
    pre.abort("x");
    expect(anySignal([pre.signal]).signal.aborted).toBe(true);
  });
});
