import { describe, expect, it } from "vitest";
import { ConfigurationError, EventBus, InMemoryMetrics, MetricsRecorder, makeEvent } from "../src/index.js";

describe("observability", () => {
  it("subscribe/unsubscribe and wildcard", () => {
    const bus = new EventBus();
    const got: string[] = [];
    const off = bus.subscribe("a", (e) => got.push(e.type));
    bus.subscribe("*", (e) => got.push(`*${e.type}`));
    bus.publish("a", "s");
    off();
    off();
    bus.publish("a", "s");
    expect(got).toEqual(["a", "*a", "*a"]);
  });

  it("isolates handler errors", () => {
    const errors: unknown[] = [];
    const bus = new EventBus({ onHandlerError: (_e, err) => errors.push(err) });
    bus.subscribe("*", () => { throw new Error("bug"); });
    let after = 0;
    bus.subscribe("*", () => after++);
    bus.publish("x", "s");
    expect(errors).toHaveLength(1);
    expect(after).toBe(1);
    expect(bus.handlerErrors).toBe(1);
    const bus2 = new EventBus({ onHandlerError: () => { throw new Error("reporter bug"); } });
    bus2.subscribe("*", () => { throw new Error("bug"); });
    expect(() => bus2.publish("x", "s")).not.toThrow();
  });

  it("sanitizes attributes and caps handlers", () => {
    const e = makeEvent("t", "s", { msg: "a\nFAKE\r", long: "x".repeat(1000) });
    expect(e.attributes["msg"]).toBe("a?FAKE?");
    expect((e.attributes["long"] as string).length).toBe(256);
    expect(Object.isFrozen(e)).toBe(true);
    const bus = new EventBus({ maxHandlers: 1 });
    bus.subscribe("a", () => undefined);
    expect(() => bus.subscribe("b", () => undefined)).toThrow(ConfigurationError);
  });

  it("metrics with cardinality cap", () => {
    const m = new InMemoryMetrics(3);
    m.increment("c", 1, { k: "1" });
    m.increment("c", 2, { k: "1" });
    m.setGauge("g", 5);
    m.observe("h", 3);
    m.observe("h", 1e9);
    m.increment("c", 1, { k: "2" });
    expect(m.counter("c", { k: "1" })).toBe(3);
    expect(m.counter("c", { k: "2" })).toBe(0);
    expect(m.gauge("g")).toBe(5);
    expect(m.histogram("h")?.count).toBe(2);
    expect(m.histogram("none")).toBeUndefined();
    expect(m.droppedSeries).toBe(1);
    expect(() => new InMemoryMetrics(0)).toThrow(ConfigurationError);
  });

  it("recorder keeps labels bounded", () => {
    const bus = new EventBus();
    const m = new InMemoryMetrics();
    const rec = new MetricsRecorder(bus, m);
    for (let i = 0; i < 100; i++) bus.publish("retry.attempt_failed", "svc", { user: `u${i}`, durationMs: 5 });
    expect(m.counter("devguard_events_total", { type: "retry.attempt_failed", source: "svc" })).toBe(100);
    expect(m.seriesCount()).toBe(2);
    rec.close();
  });
});
