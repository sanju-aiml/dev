import { describe, expect, it } from "vitest";
import { ConfigurationError, EventBus, FakeClock, IdempotencyConflict, IdempotencyGuard, IdempotencyInProgress, MemoryIdempotencyStore, SingleFlight, fingerprint, validateIdempotencyKey } from "../src/index.js";
import { deferred } from "./helpers.js";

describe("fingerprint", () => {
  it("is stable, scoped and collision resistant by construction", () => {
    const a = fingerprint("post", "/pay", '{"a":1}', { scope: "u1" });
    expect(a).toBe(fingerprint("POST", "/pay", '{"a":1}', { scope: "u1" }));
    expect(a).toHaveLength(64);
    expect(a).not.toBe(fingerprint("POST", "/pay", '{"a":1}', { scope: "u2" }));
    expect(fingerprint("GET", "/", null)).not.toBe(fingerprint("GET", "/", ""));
    expect(fingerprint("GET", "/ab", "c")).not.toBe(fingerprint("GET", "/a", "bc"));
    expect(fingerprint("GET", "/", new Uint8Array([1, 2]))).toBe(fingerprint("GET", "/", new Uint8Array([1, 2])));
  });

  it("selects headers and refuses sensitive ones", () => {
    const a = fingerprint("GET", "/", null, { headers: { "X-Version": "2" }, includeHeaders: ["x-version"] });
    const b = fingerprint("GET", "/", null, { headers: { "x-version": "3" }, includeHeaders: ["X-Version"] });
    expect(a).not.toBe(b);
    expect(() => fingerprint("GET", "/", null, { includeHeaders: ["Authorization"] })).toThrow(ConfigurationError);
  });

  it("supports HMAC", () => {
    expect(fingerprint("GET", "/", "1", { secret: "k" })).not.toBe(fingerprint("GET", "/", "1"));
  });
});

describe("SingleFlight", () => {
  it("shares one execution and its errors", async () => {
    const sf = new SingleFlight<number>();
    let calls = 0;
    const gate = deferred<number>();
    const all = Promise.all(Array.from({ length: 10 }, () => sf.do("k", () => { calls++; return gate.promise; })));
    expect(sf.inFlight).toBe(1);
    gate.resolve(5);
    expect(await all).toEqual(Array(10).fill(5));
    expect(calls).toBe(1);
    expect(sf.inFlight).toBe(0);
    await expect(sf.do("e", async () => { throw new Error("x"); })).rejects.toThrow("x");
    expect(sf.inFlight).toBe(0);
  });
});

describe("IdempotencyGuard", () => {
  it("replays, conflicts and expires", async () => {
    const clock = new FakeClock();
    const bus = new EventBus();
    const types: string[] = [];
    bus.subscribe("*", (e) => types.push(e.type));
    const g = new IdempotencyGuard({ ttlMs: 60_000, clock, events: bus });
    let calls = 0;
    const charge = async () => ({ id: ++calls });
    const fp = fingerprint("POST", "/charge", "100");
    expect(await g.execute("key-1", fp, charge)).toEqual({ id: 1 });
    expect(await g.execute("key-1", fp, charge)).toEqual({ id: 1 });
    await expect(g.execute("key-1", fingerprint("POST", "/charge", "999"), charge)).rejects.toBeInstanceOf(IdempotencyConflict);
    clock.advance(60_000);
    expect(await g.execute("key-1", fp, charge)).toEqual({ id: 2 });
    expect(types).toContain("idempotency.replayed");
    expect(types).toContain("idempotency.conflict");
  });

  it("does not store failures and rejects concurrent duplicates", async () => {
    const g = new IdempotencyGuard({ clock: new FakeClock() });
    await expect(g.execute("k", "fp", async () => { throw new Error("x"); })).rejects.toThrow();
    expect(await g.execute("k", "fp", async () => 1)).toBe(1);
    const gate = deferred<number>();
    const first = g.execute("c", "fp", () => gate.promise);
    const dupes = await Promise.allSettled(Array.from({ length: 5 }, () => g.execute("c", "fp", async () => 2)));
    expect(dupes.every((d) => d.status === "rejected" && d.reason instanceof IdempotencyInProgress)).toBe(true);
    gate.resolve(1);
    expect(await first).toBe(1);
  });

  it("validates keys and bounds the store", async () => {
    for (const bad of ["", "a b", "x".repeat(256), "naïve"]) expect(() => validateIdempotencyKey(bad)).toThrow(ConfigurationError);
    const store = new MemoryIdempotencyStore(10);
    const g = new IdempotencyGuard({ clock: new FakeClock(), store });
    for (let i = 0; i < 100; i++) await g.execute(`k${i}`, "fp", async () => 1);
    expect(store.size).toBe(10);
    expect(() => new IdempotencyGuard({ ttlMs: 0 })).toThrow(ConfigurationError);
    expect(() => new MemoryIdempotencyStore(0)).toThrow(ConfigurationError);
  });
});
