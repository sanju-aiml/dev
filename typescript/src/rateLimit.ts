/** Token bucket, leaky bucket, fixed window and sliding window rate limiters (in-memory). */
import { createHash } from "node:crypto";
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { ConfigurationError, RateLimitExceeded, StorageError } from "./errors.js";
import { emit, type EventBus } from "./observability.js";

export interface Decision {
  readonly allowed: boolean;
  readonly limit: number;
  readonly remaining: number;
  /** Milliseconds until the request could succeed (0 when allowed). */
  readonly retryAfterMs: number;
}

export interface RateLimitStore {
  /** Apply `step` to the state for `key` atomically. */
  update<S>(key: string, step: (state: S | undefined) => [S, Decision]): Decision;
}

const MAX_KEY_LEN = 128;

/** Bound key length; long or non-printable keys are replaced by their SHA-256 digest. */
export function normalizeKey(key: string): string {
  if (typeof key !== "string") throw new ConfigurationError("rate limit keys must be strings");
  // eslint-disable-next-line no-control-regex
  if (key.length > MAX_KEY_LEN || /[\u0000-\u001f\u007f]/.test(key)) {
    return "sha256:" + createHash("sha256").update(key, "utf8").digest("hex");
  }
  return key;
}

/** Bounded LRU store. Evicted keys restart with a full allowance. */
export class MemoryStore implements RateLimitStore {
  private readonly data = new Map<string, unknown>();
  evictions = 0;

  constructor(readonly maxKeys = 10_000) {
    if (!Number.isInteger(maxKeys) || maxKeys < 1) throw new ConfigurationError("maxKeys must be an integer >= 1");
  }

  update<S>(key: string, step: (state: S | undefined) => [S, Decision]): Decision {
    const [next, decision] = step(this.data.get(key) as S | undefined);
    this.data.delete(key);
    this.data.set(key, next);
    while (this.data.size > this.maxKeys) {
      const oldest = this.data.keys().next().value as string;
      this.data.delete(oldest);
      this.evictions++;
    }
    return decision;
  }

  get size(): number {
    return this.data.size;
  }

  /** @internal test helper */
  peek(key: string): unknown {
    return this.data.get(key);
  }

  clear(): void {
    this.data.clear();
  }
}

export interface LimiterOptions {
  name?: string;
  clock?: Clock;
  store?: RateLimitStore;
  events?: EventBus;
}

function positive(name: string, v: number): number {
  if (typeof v !== "number" || !(v > 0) || !Number.isFinite(v)) throw new ConfigurationError(`${name} must be a finite number > 0`);
  return v;
}

export abstract class RateLimiter<S> {
  readonly name: string;
  protected readonly clock: Clock;
  protected readonly store: RateLimitStore;
  private readonly events: EventBus | undefined;

  constructor(readonly limit: number, defaultName: string, options: LimiterOptions) {
    if (!Number.isInteger(limit) || limit < 1) throw new ConfigurationError("limit/capacity must be an integer >= 1");
    this.name = options.name ?? defaultName;
    this.clock = options.clock ?? SYSTEM_CLOCK;
    this.store = options.store ?? new MemoryStore();
    this.events = options.events;
  }

  protected abstract step(state: S | undefined, now: number, cost: number): [S, Decision];

  /** Try to consume `cost` units for `key`. Never waits. */
  acquire(key = "default", cost = 1): Decision {
    if (!Number.isInteger(cost) || cost < 1) throw new ConfigurationError("cost must be an integer >= 1");
    if (cost > this.limit) throw new ConfigurationError("cost exceeds the limiter's capacity and can never succeed");
    const k = normalizeKey(key);
    const now = this.clock.now();
    let decision: Decision;
    try {
      decision = this.store.update<S>(k, (s) => this.step(s, now, cost));
    } catch (err) {
      if (err instanceof StorageError) throw err;
      throw new StorageError("rate limit store failed", { cause: err });
    }
    if (!decision.allowed) emit(this.events, "ratelimit.rejected", this.name, { retryAfterMs: decision.retryAfterMs });
    return decision;
  }

  /** Like acquire but throws RateLimitExceeded when denied. */
  check(key = "default", cost = 1): Decision {
    const d = this.acquire(key, cost);
    if (!d.allowed) throw new RateLimitExceeded(d.retryAfterMs, d.limit);
    return d;
  }

  /**
   * Wait until `cost` units are available. Sleeps the limiter's own retryAfterMs between
   * attempts. Throws RateLimitExceeded without sleeping when the next wait would cross
   * `timeoutMs`, and rejects with the signal's reason when `signal` aborts.
   */
  async wait(key = "default", cost = 1, options: { timeoutMs?: number; signal?: AbortSignal } = {}): Promise<Decision> {
    const { timeoutMs, signal } = options;
    if (timeoutMs !== undefined && !(timeoutMs >= 0)) throw new ConfigurationError("timeoutMs must be >= 0");
    const deadline = timeoutMs === undefined ? undefined : this.clock.now() + timeoutMs;
    for (;;) {
      signal?.throwIfAborted();
      const d = this.acquire(key, cost);
      if (d.allowed) return d;
      if (deadline !== undefined && this.clock.now() + d.retryAfterMs > deadline) {
        throw new RateLimitExceeded(d.retryAfterMs, d.limit);
      }
      await this.clock.sleep(d.retryAfterMs, signal);
    }
  }
}

interface Bucket {
  level: number;
  updated: number;
}

/** Bursts up to `capacity`; refills `refillPerSecond` tokens per second. */
export class TokenBucket extends RateLimiter<Bucket> {
  readonly refillPerSecond: number;

  constructor(readonly capacity: number, refillPerSecond: number, options: LimiterOptions = {}) {
    super(capacity, "token_bucket", options);
    this.refillPerSecond = positive("refillPerSecond", refillPerSecond);
  }

  protected step(state: Bucket | undefined, now: number, cost: number): [Bucket, Decision] {
    let tokens = this.capacity;
    if (state) tokens = Math.min(this.capacity, state.level + (Math.max(0, now - state.updated) / 1000) * this.refillPerSecond);
    if (tokens >= cost) {
      tokens -= cost;
      return [{ level: tokens, updated: now }, { allowed: true, limit: this.capacity, remaining: Math.floor(tokens), retryAfterMs: 0 }];
    }
    const retryAfterMs = ((cost - tokens) / this.refillPerSecond) * 1000;
    return [{ level: tokens, updated: now }, { allowed: false, limit: this.capacity, remaining: Math.floor(tokens), retryAfterMs }];
  }
}

/** Leaky bucket as a meter: level drains at `leakPerSecond`; reject if a request would overflow. */
export class LeakyBucket extends RateLimiter<Bucket> {
  readonly leakPerSecond: number;

  constructor(readonly capacity: number, leakPerSecond: number, options: LimiterOptions = {}) {
    super(capacity, "leaky_bucket", options);
    this.leakPerSecond = positive("leakPerSecond", leakPerSecond);
  }

  protected step(state: Bucket | undefined, now: number, cost: number): [Bucket, Decision] {
    let level = 0;
    if (state) level = Math.max(0, state.level - (Math.max(0, now - state.updated) / 1000) * this.leakPerSecond);
    if (level + cost <= this.capacity) {
      level += cost;
      return [{ level, updated: now }, { allowed: true, limit: this.capacity, remaining: Math.floor(this.capacity - level), retryAfterMs: 0 }];
    }
    const retryAfterMs = ((level + cost - this.capacity) / this.leakPerSecond) * 1000;
    return [{ level, updated: now }, { allowed: false, limit: this.capacity, remaining: Math.floor(this.capacity - level), retryAfterMs }];
  }
}

interface Window {
  index: number;
  count: number;
}

/** At most `limit` per aligned window of `windowMs`. Allows up to 2x limit across a boundary. */
export class FixedWindow extends RateLimiter<Window> {
  readonly windowMs: number;

  constructor(limit: number, windowMs: number, options: LimiterOptions = {}) {
    super(limit, "fixed_window", options);
    this.windowMs = positive("windowMs", windowMs);
  }

  protected step(state: Window | undefined, now: number, cost: number): [Window, Decision] {
    const index = Math.floor(now / this.windowMs);
    let count = state && state.index === index ? state.count : 0;
    if (count + cost <= this.limit) {
      count += cost;
      return [{ index, count }, { allowed: true, limit: this.limit, remaining: this.limit - count, retryAfterMs: 0 }];
    }
    return [{ index, count }, { allowed: false, limit: this.limit, remaining: this.limit - count, retryAfterMs: Math.max(0, (index + 1) * this.windowMs - now) }];
  }
}

/** Exact sliding-window log: at most `limit` in any `windowMs`. Memory per key bounded by `limit`. */
export class SlidingWindow extends RateLimiter<number[]> {
  readonly windowMs: number;

  constructor(limit: number, windowMs: number, options: LimiterOptions = {}) {
    super(limit, "sliding_window", options);
    this.windowMs = positive("windowMs", windowMs);
  }

  protected step(state: number[] | undefined, now: number, cost: number): [number[], Decision] {
    const log = state ?? [];
    let drop = 0;
    while (drop < log.length && (log[drop] as number) + this.windowMs <= now) drop++;
    if (drop) log.splice(0, drop);
    if (log.length + cost <= this.limit) {
      for (let i = 0; i < cost; i++) log.push(now);
      return [log, { allowed: true, limit: this.limit, remaining: this.limit - log.length, retryAfterMs: 0 }];
    }
    const needed = log.length + cost - this.limit;
    const retryAfterMs = Math.max(0, (log[needed - 1] as number) + this.windowMs - now);
    return [log, { allowed: false, limit: this.limit, remaining: this.limit - log.length, retryAfterMs }];
  }
}
