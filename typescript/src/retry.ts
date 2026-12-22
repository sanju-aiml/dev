/** Retry with capped exponential backoff and full jitter. */
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { CircuitOpenError, ConfigurationError, DeadlineExceeded, RetryError, isAbortError } from "./errors.js";
import { emit, type EventBus } from "./observability.js";
import type { Deadline } from "./timeout.js";

export interface AttemptInfo {
  readonly attempt: number;
  readonly delayMs: number;
  readonly error: unknown;
  readonly elapsedMs: number;
}

export interface RetryOptions {
  maxAttempts?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  multiplier?: number;
  jitter?: "full" | "none";
  /**
   * Return false to stop retrying for this error. Abort errors are never retried,
   * and the default also refuses CircuitOpenError (retrying an open circuit only adds load).
   */
  retryIf?: (error: unknown) => boolean;
  maxTotalDelayMs?: number;
  name?: string;
  clock?: Clock;
  random?: () => number;
  onRetry?: (info: AttemptInfo) => void;
  events?: EventBus;
}

export interface CallOptions {
  signal?: AbortSignal;
  deadline?: Deadline;
}

export class Retry {
  readonly maxAttempts: number;
  readonly baseDelayMs: number;
  readonly maxDelayMs: number;
  readonly multiplier: number;
  readonly jitter: "full" | "none";
  readonly maxTotalDelayMs: number | undefined;
  readonly name: string;
  private readonly retryIf: (error: unknown) => boolean;
  private readonly clock: Clock;
  private readonly random: () => number;
  private readonly onRetry: RetryOptions["onRetry"];
  private readonly events: EventBus | undefined;

  constructor(options: RetryOptions = {}) {
    this.maxAttempts = options.maxAttempts ?? 3;
    this.baseDelayMs = options.baseDelayMs ?? 100;
    this.maxDelayMs = options.maxDelayMs ?? 10_000;
    this.multiplier = options.multiplier ?? 2;
    this.jitter = options.jitter ?? "full";
    this.maxTotalDelayMs = options.maxTotalDelayMs;
    this.name = options.name ?? "retry";
    this.retryIf = options.retryIf ?? ((e) => !(e instanceof CircuitOpenError));
    this.clock = options.clock ?? SYSTEM_CLOCK;
    this.random = options.random ?? Math.random;
    this.onRetry = options.onRetry;
    this.events = options.events;
    if (!Number.isInteger(this.maxAttempts) || this.maxAttempts < 1) throw new ConfigurationError("maxAttempts must be an integer >= 1");
    if (this.maxAttempts > 100) throw new ConfigurationError("maxAttempts above 100 is almost certainly a retry storm");
    if (this.baseDelayMs < 0 || this.maxDelayMs < 0) throw new ConfigurationError("delays must be non-negative");
    if (this.maxDelayMs < this.baseDelayMs) throw new ConfigurationError("maxDelayMs must be >= baseDelayMs");
    if (this.multiplier < 1) throw new ConfigurationError("multiplier must be >= 1");
    if (this.jitter !== "full" && this.jitter !== "none") throw new ConfigurationError("jitter must be 'full' or 'none'");
    if (this.maxTotalDelayMs !== undefined && this.maxTotalDelayMs < 0) throw new ConfigurationError("maxTotalDelayMs must be >= 0");
  }

  backoffCap(attempt: number): number {
    const raw = this.baseDelayMs * this.multiplier ** Math.min(attempt - 1, 1024);
    return Math.min(this.maxDelayMs, Number.isFinite(raw) ? raw : this.maxDelayMs);
  }

  private delay(attempt: number): number {
    const cap = this.backoffCap(attempt);
    if (this.jitter === "none") return cap;
    const r = this.random();
    if (!(r >= 0 && r <= 1)) throw new ConfigurationError("random source must return values in [0, 1]");
    return cap * r;
  }

  /** Execute `fn`, retrying failures. `fn` receives the attempt number (1-based) and the signal. */
  async execute<T>(fn: (ctx: { attempt: number; signal: AbortSignal | undefined }) => Promise<T>, options: CallOptions = {}): Promise<T> {
    const start = this.clock.now();
    let slept = 0;
    for (let attempt = 1; ; attempt++) {
      try {
        const result = await fn({ attempt, signal: options.signal });
        if (attempt > 1) emit(this.events, "retry.succeeded", this.name, { attempts: attempt });
        return result;
      } catch (error) {
        const aborted = options.signal?.aborted === true || isAbortError(error);
        const stop = aborted || attempt >= this.maxAttempts || !this.retryIf(error);
        if (stop) {
          emit(this.events, "retry.exhausted", this.name, { attempts: attempt });
          if (aborted || !this.retryIf(error)) throw error;
          throw new RetryError(attempt, error);
        }
        const delay = this.delay(attempt);
        if (this.maxTotalDelayMs !== undefined && slept + delay > this.maxTotalDelayMs) {
          throw new RetryError(attempt, error);
        }
        if (options.deadline && options.deadline.remaining() <= delay) {
          throw new DeadlineExceeded("deadline exceeded while retrying", { cause: error });
        }
        emit(this.events, "retry.attempt_failed", this.name, { attempt, delayMs: delay });
        this.onRetry?.({ attempt, delayMs: delay, error, elapsedMs: this.clock.now() - start });
        await this.clock.sleep(delay, options.signal);
        slept += delay;
      }
    }
  }

  /** Wrap a function so every call is retried. */
  wrap<A extends unknown[], T>(fn: (...args: A) => Promise<T>): (...args: A) => Promise<T> {
    return (...args: A) => this.execute(() => fn(...args));
  }
}
