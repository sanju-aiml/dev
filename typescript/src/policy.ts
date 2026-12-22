/**
 * Composable policy. Fixed execution order (outermost first):
 *   fallback -> cache -> rate limit -> bulkhead -> total timeout -> retry
 *     -> circuit breaker -> attempt timeout -> fn
 * Caching requires an explicit `cacheKey` so caller identity is never left out by accident.
 */
import type { Bulkhead } from "./bulkhead.js";
import type { Cache } from "./cache.js";
import type { CircuitBreaker } from "./circuitBreaker.js";
import { ConfigurationError, isAbortError } from "./errors.js";
import type { RateLimiter } from "./rateLimit.js";
import type { Retry } from "./retry.js";
import { Deadline, withTimeout } from "./timeout.js";

export interface PolicyOptions<A extends unknown[]> {
  retry?: Retry;
  circuitBreaker?: CircuitBreaker;
  rateLimiter?: Pick<RateLimiter<unknown>, "check">;
  rateLimitKey?: (...args: A) => string;
  cache?: Cache<unknown>;
  cacheKey?: (...args: A) => string;
  bulkhead?: Bulkhead;
  /** Total timeout across all attempts (ms). */
  timeoutMs?: number;
  /** Per-attempt timeout (ms). */
  attemptTimeoutMs?: number;
  fallback?: (error: unknown) => unknown;
  name?: string;
}

export type GuardedFn<A extends unknown[], T> = (signal: AbortSignal | undefined, ...args: A) => Promise<T>;

export class Policy<A extends unknown[] = unknown[]> {
  readonly name: string;

  constructor(private readonly o: PolicyOptions<A> = {}) {
    this.name = o.name ?? "policy";
    if (o.cache && !o.cacheKey) throw new ConfigurationError("cache requires cacheKey: build keys that include the caller's identity");
    for (const k of ["timeoutMs", "attemptTimeoutMs"] as const) {
      const v = o[k];
      if (v !== undefined && !(v > 0)) throw new ConfigurationError(`${k} must be > 0`);
    }
    if (o.timeoutMs !== undefined && o.attemptTimeoutMs !== undefined && o.attemptTimeoutMs > o.timeoutMs) {
      throw new ConfigurationError("attemptTimeoutMs must not exceed timeoutMs");
    }
  }

  /** Run `fn` through the policy. `fn` receives an AbortSignal it should forward to I/O. */
  async execute<T>(fn: GuardedFn<A, T>, args: A, options: { signal?: AbortSignal } = {}): Promise<T> {
    try {
      if (this.o.cache && this.o.cacheKey) {
        const key = this.o.cacheKey(...args);
        return (await this.o.cache.getOrSet(key, () => this.limited(fn, args, options.signal))) as T;
      }
      return await this.limited(fn, args, options.signal);
    } catch (err) {
      if (this.o.fallback && !isAbortError(err)) return this.o.fallback(err) as T;
      throw err;
    }
  }

  private async limited<T>(fn: GuardedFn<A, T>, args: A, signal: AbortSignal | undefined): Promise<T> {
    if (this.o.rateLimiter) this.o.rateLimiter.check(this.o.rateLimitKey ? this.o.rateLimitKey(...args) : "default");
    if (this.o.bulkhead) return this.o.bulkhead.execute(() => this.total(fn, args, signal));
    return this.total(fn, args, signal);
  }

  private async total<T>(fn: GuardedFn<A, T>, args: A, signal: AbortSignal | undefined): Promise<T> {
    if (this.o.timeoutMs === undefined) return this.retried(fn, args, signal, undefined);
    const deadline = Deadline.after(this.o.timeoutMs);
    return withTimeout((s) => this.retried(fn, args, s, deadline), this.o.timeoutMs, signal ? { signal } : {});
  }

  private async retried<T>(fn: GuardedFn<A, T>, args: A, signal: AbortSignal | undefined, deadline: Deadline | undefined): Promise<T> {
    const invoke = (): Promise<T> => {
      if (this.o.attemptTimeoutMs === undefined) return fn(signal, ...args);
      return withTimeout((s) => fn(s, ...args), this.o.attemptTimeoutMs, signal ? { signal } : {});
    };
    const attempt = (): Promise<T> => (this.o.circuitBreaker ? this.o.circuitBreaker.execute(invoke) : invoke());
    if (!this.o.retry) return attempt();
    const opts: { signal?: AbortSignal; deadline?: Deadline } = {};
    if (signal) opts.signal = signal;
    if (deadline) opts.deadline = deadline;
    return this.o.retry.execute(attempt, opts);
  }

  health(): Record<string, unknown> {
    const out: Record<string, unknown> = { name: this.name };
    if (this.o.circuitBreaker) out["circuit"] = this.o.circuitBreaker.state;
    if (this.o.cache) out["cache"] = this.o.cache.stats();
    if (this.o.bulkhead) out["bulkheadActive"] = this.o.bulkhead.active;
    return out;
  }
}

