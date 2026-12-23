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
  /** Return false to stop retrying for this error. Abort errors are never retried. */
  retryIf?: (error: unknown) => boolean;
  /**
   * Retry CircuitOpenError. Off by default, whatever retryIf says: retrying an open
   * circuit only adds load to a dependency that is already failing.
   */
  retryOpenCircuit?: boolean;
  /**
   * Wait at least the retry-after an error carries (HTTP Retry-After, rate-limit and
   * circuit hints). If it exceeds maxDelayMs, stop instead of retrying early. Default true.
   */
  respectRetryAfter?: boolean;
  maxTotalDelayMs?: number;
  name?: string;
  clock?: Clock;
  random?: () => number;
  onRetry?: (info: AttemptInfo) => void;
  events?: EventBus;
}

/** Parse an HTTP Retry-After value (delta-seconds or HTTP-date) into milliseconds. */
export function parseRetryAfter(value: string | null | undefined, now: number = Date.now()): number | undefined {
  if (value === null || value === undefined) return undefined;
  const text = value.trim();
  if (!text) return undefined;
  if (/^\d+$/.test(text)) return Number(text) * 1000;
  // HTTP-date (IMF-fixdate) only; reject bare numbers with signs or decimals.
  if (!/[a-zA-Z]/.test(text)) return undefined;
  const when = Date.parse(text);
  if (Number.isNaN(when)) return undefined;
  return Math.max(0, when - now);
}

function headerValue(headers: unknown, name: string): string | undefined {
  if (!headers || typeof headers !== "object") return undefined;
  const h = headers as { get?: (n: string) => unknown } & Record<string, unknown>;
  const v = typeof h.get === "function" ? h.get(name) : (h[name] ?? h[name.toLowerCase()]);
  return typeof v === "string" ? v : undefined;
}

/**
 * Minimum wait (ms) carried by an error: a numeric `retryAfterMs` (RateLimitExceeded,
 * CircuitOpenError, RetryableHttpStatus) or a Retry-After header on `error.response`
 * (fetch Response, axios-style responses).
 */
export function retryAfterHint(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const ms = (error as { retryAfterMs?: unknown }).retryAfterMs;
  if (typeof ms === "number" && Number.isFinite(ms) && ms >= 0) return ms;
  const response = (error as { response?: { headers?: unknown } }).response;
  return parseRetryAfter(headerValue(response?.headers, "retry-after"));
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
  readonly retryOpenCircuit: boolean;
  readonly respectRetryAfter: boolean;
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
    this.retryIf = options.retryIf ?? (() => true);
    this.retryOpenCircuit = options.retryOpenCircuit ?? false;
    this.respectRetryAfter = options.respectRetryAfter ?? true;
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
        // Filters are evaluated once per failure.
        const retryable =
          !aborted && (this.retryOpenCircuit || !(error instanceof CircuitOpenError)) && this.retryIf(error);
        if (!retryable || attempt >= this.maxAttempts) {
          emit(this.events, "retry.exhausted", this.name, { attempts: attempt });
          if (!retryable) throw error;
          throw new RetryError(attempt, error);
        }
        let delay = this.delay(attempt);
        if (this.respectRetryAfter) {
          const hint = retryAfterHint(error);
          if (hint !== undefined) {
            if (hint > this.maxDelayMs) throw new RetryError(attempt, error);
            delay = Math.max(delay, hint);
          }
        }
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
