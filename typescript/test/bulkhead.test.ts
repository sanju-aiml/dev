import { describe, expect, it } from "vitest";
import { Bulkhead, BulkheadFull, ConfigurationError } from "../src/index.js";
import { deferred, tick } from "./helpers.js";

describe("Bulkhead", () => {
  it("limits concurrency and rejects overflow", async () => {
    const bh = new Bulkhead(2);
    const gate = deferred();
    const running = [bh.execute(() => gate.promise), bh.execute(() => gate.promise)];
    await tick();
    expect(bh.active).toBe(2);
    await expect(bh.execute(async () => 1)).rejects.toBeInstanceOf(BulkheadFull);
    gate.resolve();
    await Promise.all(running);
    expect(bh.active).toBe(0);
  });

  it("queues with a bounded wait and hands the slot over", async () => {
    const bh = new Bulkhead(1, { maxQueue: 1, maxWaitMs: 1000 });
    const gate = deferred();
    const first = bh.execute(() => gate.promise);
    await tick();
    const queued = bh.execute(async () => "ran");
    await expect(bh.execute(async () => 1)).rejects.toBeInstanceOf(BulkheadFull);
    expect(bh.queued).toBe(1);
    gate.resolve();
    await first;
    expect(await queued).toBe("ran");
    expect(bh.active).toBe(0);
  });

  it("times out queued callers and releases on error", async () => {
    const bh = new Bulkhead(1, { maxQueue: 5, maxWaitMs: 10 });
    const gate = deferred();
    const first = bh.execute(() => gate.promise);
    await expect(bh.execute(async () => 1)).rejects.toBeInstanceOf(BulkheadFull);
    gate.resolve();
    await first;
    await expect(bh.execute(async () => { throw new Error("x"); })).rejects.toThrow("x");
    expect(bh.active).toBe(0);
  });

  it.each([[0, {}], [1, { maxQueue: -1 }], [1, { maxWaitMs: -1 }]] as const)("invalid %s %o", (n, o) => {
    expect(() => new Bulkhead(n, o)).toThrow(ConfigurationError);
  });
});
