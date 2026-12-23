import { describe, expect, it } from "vitest";
import { Cache, ConfigurationError, EventBus, FakeClock, makeKey } from "../src/index.js";
import { deferred } from "./helpers.js";

describe("Cache", () => {
  it("expires exactly at ttl", () => {
    const clock = new FakeClock();
    const c = new Cache<number>({ ttlMs: 10_000, clock });
    c.set("k", 1);
    clock.advance(9_999);
    expect(c.get("k")).toBe(1);
    clock.advance(1);
    expect(c.get("k")).toBeUndefined();
    expect(c.stats().expirations).toBe(1);
  });

  it("evicts least recently used", () => {
    const bus = new EventBus();
    let ev = 0;
    bus.subscribe("cache.evicted", () => ev++);
    const c = new Cache<number>({ maxSize: 2, clock: new FakeClock(), events: bus });
    c.set("a", 1);
    c.set("b", 2);
    c.get("a");
    c.set("c", 3);
    expect([c.has("a"), c.has("b"), c.has("c")]).toEqual([true, false, true]);
    expect(ev).toBe(1);
  });

  it("invalidation, purge and stats", () => {
    const clock = new FakeClock();
    const c = new Cache<number>({ clock });
    c.set("user:1:a", 1);
    c.set("user:1:b", 1);
    c.set("user:2:a", 1, 5);
    expect(c.invalidatePrefix("user:1:")).toBe(2);
    clock.advance(10);
    expect(c.purgeExpired()).toBe(1);
    c.get("nope");
    expect(c.stats()).toMatchObject({ misses: 1, size: 0 });
    c.set("x", 1);
    expect(c.delete("x")).toBe(true);
    c.set("y", 1);
    c.clear();
    expect(c.size).toBe(0);
  });

  it("single-flight getOrSet, errors not cached", async () => {
    const c = new Cache<number>({ clock: new FakeClock() });
    let calls = 0;
    const gate = deferred<number>();
    const all = Promise.all(Array.from({ length: 20 }, () => c.getOrSet("k", () => { calls++; return gate.promise; })));
    gate.resolve(7);
    expect(await all).toEqual(Array(20).fill(7));
    expect(calls).toBe(1);
    expect(c.inflightCount).toBe(0);
    await expect(c.getOrSet("e", async () => { throw new Error("x"); })).rejects.toThrow("x");
    expect(await c.getOrSet("e", async () => 1)).toBe(1);
    expect(await c.getOrSet("e", async () => 2)).toBe(1);
  });

  it("bounded memory", () => {
    const c = new Cache<string>({ maxSize: 50, clock: new FakeClock() });
    for (let i = 0; i < 10_000; i++) c.set(`k${i}`, "x".repeat(100));
    expect(c.size).toBe(50);
  });

  it("makeKey is deterministic, typed and hides values", () => {
    expect(makeKey("ns", 1, { a: 1, b: 2 })).toBe(makeKey("ns", 1, { b: 2, a: 1 }));
    expect(makeKey("ns", 1)).not.toBe(makeKey("ns", "1"));
    expect(makeKey("ns", "a", "bc")).not.toBe(makeKey("ns", "ab", "c"));
    expect(makeKey("ns", "secret")).not.toContain("secret");
    expect(() => makeKey("ns", NaN)).toThrow(TypeError);
    expect(() => makeKey("ns", new Date())).toThrow(TypeError);
    expect(() => makeKey("bad:ns")).toThrow(ConfigurationError);
  });

  it("validates config", () => {
    expect(() => new Cache({ maxSize: 0 })).toThrow(ConfigurationError);
    expect(() => new Cache({ ttlMs: 0 })).toThrow(ConfigurationError);
    expect(() => new Cache().set("k", 1, -1)).toThrow(ConfigurationError);
  });
});

describe("undefined as a value (production audit #12)", () => {
  it("caches undefined and tells it apart from a miss with has()", async () => {
    const c = new Cache<string | undefined>({ maxSize: 4, ttlMs: 10_000, clock: new FakeClock() });
    c.set("k", undefined);
    expect(c.get("k")).toBeUndefined();
    expect(c.has("k")).toBe(true);
    expect(c.has("absent")).toBe(false);
    let calls = 0;
    const factory = async () => { calls++; return undefined; };
    expect(await c.getOrSet("n", factory)).toBeUndefined();
    expect(await c.getOrSet("n", factory)).toBeUndefined();
    expect(calls).toBe(1);
  });
});
