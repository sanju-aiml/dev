import { describe, expect, it } from "vitest";
import { CircuitBreaker, CircuitOpenError, ConfigurationError, EventBus, FakeClock } from "../src/index.js";
import { deferred } from "./helpers.js";

const boom = async () => {
  throw new Error("down");
};
const ok = async () => "ok";

async function trip(cb: CircuitBreaker, n: number) {
  for (let i = 0; i < n; i++) await expect(cb.execute(boom)).rejects.toThrow("down");
}

describe("CircuitBreaker", () => {
  it("opens after threshold and rejects with retryAfter", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 3, recoveryTimeoutMs: 1000, clock });
    await trip(cb, 2);
    expect(cb.state).toBe("closed");
    await trip(cb, 1);
    expect(cb.state).toBe("open");
    const err = await cb.execute(ok).catch((e) => e);
    expect(err).toBeInstanceOf(CircuitOpenError);
    expect(err.retryAfterMs).toBe(1000);
  });

  it("success resets the consecutive failure count", async () => {
    const cb = new CircuitBreaker({ failureThreshold: 3, clock: new FakeClock() });
    await trip(cb, 2);
    await cb.execute(ok);
    await trip(cb, 2);
    expect(cb.state).toBe("closed");
  });

  it("recovers through half-open with success threshold", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 1, recoveryTimeoutMs: 500, successThreshold: 2, clock });
    await trip(cb, 1);
    clock.advance(499);
    expect(cb.state).toBe("open");
    clock.advance(1);
    expect(cb.state).toBe("half_open");
    await cb.execute(ok);
    expect(cb.state).toBe("half_open");
    await cb.execute(ok);
    expect(cb.state).toBe("closed");
  });

  it("re-opens on half-open failure", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 1, recoveryTimeoutMs: 500, clock });
    await trip(cb, 1);
    clock.advance(500);
    await trip(cb, 1);
    expect(cb.state).toBe("open");
  });

  it("admits a single concurrent probe", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 1, recoveryTimeoutMs: 1, clock });
    await trip(cb, 1);
    clock.advance(1);
    const gate = deferred<string>();
    const first = cb.execute(() => gate.promise);
    const others = await Promise.allSettled(Array.from({ length: 10 }, () => cb.execute(ok)));
    expect(others.every((o) => o.status === "rejected" && o.reason instanceof CircuitOpenError)).toBe(true);
    gate.resolve("probe");
    expect(await first).toBe("probe");
    expect(cb.state).toBe("closed");
  });

  it("aborted probes release the slot without counting", async () => {
    const clock = new FakeClock();
    const cb = new CircuitBreaker({ failureThreshold: 1, recoveryTimeoutMs: 1, clock });
    await trip(cb, 1);
    clock.advance(1);
    await expect(cb.execute(async () => { throw new DOMException("x", "AbortError"); })).rejects.toBeTruthy();
    expect(cb.snapshot()).toMatchObject({ state: "half_open", halfOpenInFlight: 0 });
    expect(await cb.execute(ok)).toBe("ok");
  });

  it("isFailure filter and listeners with isolation", async () => {
    const bus = new EventBus();
    const events: unknown[] = [];
    bus.subscribe("circuit.state_changed", (e) => events.push(e.attributes));
    const cb = new CircuitBreaker({ failureThreshold: 1, isFailure: (e) => !(e instanceof TypeError), clock: new FakeClock(), events: bus });
    await expect(cb.execute(async () => { throw new TypeError("ignored"); })).rejects.toThrow();
    expect(cb.state).toBe("closed");
    const transitions: string[] = [];
    const off = cb.onStateChange(() => { throw new Error("listener bug"); });
    cb.onStateChange((f, t) => transitions.push(`${f}->${t}`));
    await trip(cb, 1);
    off();
    expect(transitions).toEqual(["closed->open"]);
    expect(cb.listenerErrors).toBe(1);
    expect(events).toEqual([{ from: "closed", to: "open" }]);
    cb.reset();
    expect(cb.state).toBe("closed");
    cb.forceOpen();
    expect(cb.state).toBe("open");
  });

  it("many concurrent failures open exactly once", async () => {
    const cb = new CircuitBreaker({ failureThreshold: 10, clock: new FakeClock() });
    const t: string[] = [];
    cb.onStateChange((f, to) => t.push(to));
    await Promise.allSettled(Array.from({ length: 100 }, () => cb.execute(boom)));
    expect(t).toEqual(["open"]);
  });

  it("wrap", async () => {
    const cb = new CircuitBreaker();
    expect(await cb.wrap(async (x: number) => x * 2)(3)).toBe(6);
  });

  it.each([{ failureThreshold: 0 }, { recoveryTimeoutMs: 0 }, { successThreshold: 0 }, { halfOpenMaxCalls: 1.5 }])("invalid %o", (o) => {
    expect(() => new CircuitBreaker(o)).toThrow(ConfigurationError);
  });

  describe("stale in-flight results (production audit #1)", () => {
    it("a late failure from before recovery does not count", async () => {
      const clock = new FakeClock();
      const cb = new CircuitBreaker({ failureThreshold: 2, recoveryTimeoutMs: 1000, clock });
      const gate = deferred<string>();
      const slow = cb.execute(async () => { await gate.promise; throw new Error("late"); });
      await trip(cb, 2);
      clock.advance(1000);
      await cb.execute(ok);
      expect(cb.state).toBe("closed");
      gate.resolve("go");
      await expect(slow).rejects.toThrow("late");
      expect(cb.snapshot().consecutiveFailures).toBe(0);
      await trip(cb, 1);
      expect(cb.state).toBe("closed");
    });

    it("a late success does not reset a new failure streak", async () => {
      const clock = new FakeClock();
      const cb = new CircuitBreaker({ failureThreshold: 2, recoveryTimeoutMs: 1000, clock });
      const gate = deferred<string>();
      const slow = cb.execute(() => gate.promise);
      await trip(cb, 2);
      clock.advance(1000);
      await cb.execute(ok);
      await trip(cb, 1);
      gate.resolve("late ok");
      await slow;
      expect(cb.snapshot().consecutiveFailures).toBe(1);
      await trip(cb, 1);
      expect(cb.state).toBe("open");
    });

    it("a probe in flight cannot close the circuit after forceOpen", async () => {
      const clock = new FakeClock();
      const cb = new CircuitBreaker({ failureThreshold: 1, recoveryTimeoutMs: 1, clock });
      await trip(cb, 1);
      clock.advance(1);
      const gate = deferred<string>();
      const probe = cb.execute(() => gate.promise);
      cb.forceOpen();
      gate.resolve("ok");
      await probe;
      expect(cb.state).toBe("open");
    });

    it("reset discards in-flight results", async () => {
      const cb = new CircuitBreaker({ failureThreshold: 1, clock: new FakeClock() });
      const gate = deferred<string>();
      const slow = cb.execute(async () => { await gate.promise; throw new Error("late"); });
      cb.reset();
      gate.resolve("go");
      await expect(slow).rejects.toThrow();
      expect(cb.state).toBe("closed");
    });
  });
});
