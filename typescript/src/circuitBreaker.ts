/**
 * Circuit breaker: CLOSED -> OPEN after `failureThreshold` consecutive failures;
 * OPEN -> HALF_OPEN after `recoveryTimeoutMs`; HALF_OPEN admits at most
 * `halfOpenMaxCalls` concurrent probes; `successThreshold` successes close it,
 * any failure re-opens it. JavaScript runs callbacks one at a time, so state
 * updates are atomic between awaits.
 */
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { CircuitOpenError, ConfigurationError, isAbortError } from "./errors.js";
import { emit, type EventBus } from "./observability.js";

export type CircuitState = "closed" | "open" | "half_open";

export interface CircuitBreakerOptions {
  name?: string;
  failureThreshold?: number;
  recoveryTimeoutMs?: number;
  successThreshold?: number;
  halfOpenMaxCalls?: number;
  /** Return true if the error should count as a failure (default: all errors except aborts). */
  isFailure?: (error: unknown) => boolean;
  clock?: Clock;
  events?: EventBus;
}

export interface CircuitSnapshot {
  name: string;
  state: CircuitState;
  consecutiveFailures: number;
  halfOpenSuccesses: number;
  halfOpenInFlight: number;
  openedAt: number | undefined;
}

type Listener = (from: CircuitState, to: CircuitState) => void;

export class CircuitBreaker {
  readonly name: string;
  readonly failureThreshold: number;
  readonly recoveryTimeoutMs: number;
  readonly successThreshold: number;
  readonly halfOpenMaxCalls: number;
  private readonly isFailure: (error: unknown) => boolean;
  private readonly clock: Clock;
  private readonly events: EventBus | undefined;
  private current: CircuitState = "closed";
  private failures = 0;
  private halfOpenSuccesses = 0;
  private halfOpenInFlight = 0;
  private openedAt: number | undefined;
  private readonly listeners: Listener[] = [];
  /** Number of state-change listeners that threw (they never affect the call). */
  listenerErrors = 0;

  constructor(options: CircuitBreakerOptions = {}) {
    this.name = options.name ?? "circuit";
    this.failureThreshold = options.failureThreshold ?? 5;
    this.recoveryTimeoutMs = options.recoveryTimeoutMs ?? 30_000;
    this.successThreshold = options.successThreshold ?? 1;
    this.halfOpenMaxCalls = options.halfOpenMaxCalls ?? 1;
    this.isFailure = options.isFailure ?? (() => true);
    this.clock = options.clock ?? SYSTEM_CLOCK;
    this.events = options.events;
    for (const [k, v] of [["failureThreshold", this.failureThreshold], ["successThreshold", this.successThreshold], ["halfOpenMaxCalls", this.halfOpenMaxCalls]] as const) {
      if (!Number.isInteger(v) || v < 1) throw new ConfigurationError(`${k} must be an integer >= 1`);
    }
    if (!(this.recoveryTimeoutMs > 0)) throw new ConfigurationError("recoveryTimeoutMs must be > 0");
  }

  get state(): CircuitState {
    this.maybeHalfOpen();
    return this.current;
  }

  snapshot(): CircuitSnapshot {
    this.maybeHalfOpen();
    return {
      name: this.name,
      state: this.current,
      consecutiveFailures: this.failures,
      halfOpenSuccesses: this.halfOpenSuccesses,
      halfOpenInFlight: this.halfOpenInFlight,
      openedAt: this.openedAt,
    };
  }

  onStateChange(listener: Listener): () => void {
    this.listeners.push(listener);
    return () => {
      const i = this.listeners.indexOf(listener);
      if (i >= 0) this.listeners.splice(i, 1);
    };
  }

  private transition(to: CircuitState): void {
    const from = this.current;
    if (from === to) return;
    this.current = to;
    if (to === "open") {
      this.openedAt = this.clock.now();
      this.halfOpenSuccesses = 0;
    } else if (to === "half_open") {
      this.halfOpenSuccesses = 0;
      this.halfOpenInFlight = 0;
    } else {
      this.failures = 0;
      this.openedAt = undefined;
      this.halfOpenSuccesses = 0;
    }
    emit(this.events, "circuit.state_changed", this.name, { from, to });
    for (const l of [...this.listeners]) {
      try {
        l(from, to);
      } catch {
        this.listenerErrors++;
      }
    }
  }

  private maybeHalfOpen(): void {
    if (this.current === "open" && this.openedAt !== undefined && this.clock.now() - this.openedAt >= this.recoveryTimeoutMs) {
      this.transition("half_open");
    }
  }

  private acquire(): boolean {
    this.maybeHalfOpen();
    if (this.current === "closed") return false;
    if (this.current === "half_open" && this.halfOpenInFlight < this.halfOpenMaxCalls) {
      this.halfOpenInFlight++;
      return true;
    }
    const retryAfter =
      this.current === "open" && this.openedAt !== undefined
        ? Math.max(0, this.recoveryTimeoutMs - (this.clock.now() - this.openedAt))
        : 0;
    emit(this.events, "circuit.rejected", this.name, { state: this.current });
    throw new CircuitOpenError(this.name, retryAfter);
  }

  private record(probe: boolean, failed: boolean, neutral: boolean): void {
    if (probe) this.halfOpenInFlight = Math.max(0, this.halfOpenInFlight - 1);
    if (this.current === "half_open" && probe) {
      if (failed) this.transition("open");
      else if (!neutral && ++this.halfOpenSuccesses >= this.successThreshold) this.transition("closed");
    } else if (this.current === "closed") {
      if (failed) {
        if (++this.failures >= this.failureThreshold) this.transition("open");
      } else if (!neutral) {
        this.failures = 0;
      }
    }
  }

  async execute<T>(fn: () => Promise<T>): Promise<T> {
    const probe = this.acquire();
    let result: T;
    try {
      result = await fn();
    } catch (error) {
      const neutral = isAbortError(error) || !this.isFailure(error);
      this.record(probe, !neutral, neutral);
      throw error;
    }
    this.record(probe, false, false);
    return result;
  }

  wrap<A extends unknown[], T>(fn: (...args: A) => Promise<T>): (...args: A) => Promise<T> {
    return (...args: A) => this.execute(() => fn(...args));
  }

  reset(): void {
    this.transition("closed");
    this.failures = 0;
  }

  forceOpen(): void {
    this.transition("open");
  }
}
