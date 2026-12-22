/**
 * Bounded TTL + LRU cache with single-flight `getOrSet`.
 * Include every input that changes the response (user, tenant, permissions) in the key.
 */
import { createHash } from "node:crypto";
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { ConfigurationError } from "./errors.js";
import { emit, type EventBus } from "./observability.js";

export interface CacheStats {
  hits: number;
  misses: number;
  evictions: number;
  expirations: number;
  size: number;
  maxSize: number;
}

function canonical(value: unknown): unknown {
  if (value === null || typeof value === "string" || typeof value === "boolean") return value;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new TypeError("non-finite numbers cannot be part of a cache key");
    return value;
  }
  if (Array.isArray(value)) return value.map(canonical);
  if (typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) {
    const out: Record<string, unknown> = {};
    for (const k of Object.keys(value as object).sort()) out[k] = canonical((value as Record<string, unknown>)[k]);
    return out;
  }
  throw new TypeError(`unsupported cache key part: ${typeof value}`);
}

/** Deterministic key `"<namespace>:<sha256>"`; object key order does not matter, types are preserved. */
export function makeKey(namespace: string, ...parts: unknown[]): string {
  // eslint-disable-next-line no-control-regex
  if (!namespace || namespace.includes(":") || /[\u0000-\u001f]/.test(namespace)) {
    throw new ConfigurationError("namespace must be non-empty, printable, without ':'");
  }
  const payload = JSON.stringify(canonical(parts));
  return `${namespace}:${createHash("sha256").update(payload).digest("hex")}`;
}

interface Entry<V> {
  value: V;
  expiresAt: number;
}

export interface CacheOptions {
  maxSize?: number;
  ttlMs?: number;
  name?: string;
  clock?: Clock;
  events?: EventBus;
}

export class Cache<V> {
  readonly maxSize: number;
  readonly ttlMs: number;
  readonly name: string;
  private readonly clock: Clock;
  private readonly events: EventBus | undefined;
  private readonly data = new Map<string, Entry<V>>();
  private readonly inflight = new Map<string, Promise<V>>();
  private hits = 0;
  private misses = 0;
  private evictions = 0;
  private expirations = 0;

  constructor(options: CacheOptions = {}) {
    this.maxSize = options.maxSize ?? 1024;
    this.ttlMs = options.ttlMs ?? 60_000;
    this.name = options.name ?? "cache";
    this.clock = options.clock ?? SYSTEM_CLOCK;
    this.events = options.events;
    if (!Number.isInteger(this.maxSize) || this.maxSize < 1) throw new ConfigurationError("maxSize must be an integer >= 1");
    if (!(this.ttlMs > 0)) throw new ConfigurationError("ttlMs must be > 0");
  }

  private lookup(key: string): Entry<V> | undefined {
    const e = this.data.get(key);
    if (!e) return undefined;
    if (this.clock.now() >= e.expiresAt) {
      this.data.delete(key);
      this.expirations++;
      return undefined;
    }
    this.data.delete(key);
    this.data.set(key, e); // LRU touch
    return e;
  }

  get(key: string): V | undefined {
    const e = this.lookup(key);
    if (e) this.hits++;
    else this.misses++;
    return e?.value;
  }

  has(key: string): boolean {
    return this.lookup(key) !== undefined;
  }

  set(key: string, value: V, ttlMs: number = this.ttlMs): void {
    if (typeof key !== "string") throw new ConfigurationError("cache keys must be strings");
    if (!(ttlMs > 0)) throw new ConfigurationError("ttlMs must be > 0");
    this.data.delete(key);
    this.data.set(key, { value, expiresAt: this.clock.now() + ttlMs });
    let evicted = 0;
    while (this.data.size > this.maxSize) {
      this.data.delete(this.data.keys().next().value as string);
      this.evictions++;
      evicted++;
    }
    if (evicted) emit(this.events, "cache.evicted", this.name, { count: evicted });
  }

  delete(key: string): boolean {
    return this.data.delete(key);
  }

  /** Remove keys starting with `prefix`. O(n). */
  invalidatePrefix(prefix: string): number {
    let n = 0;
    for (const k of [...this.data.keys()]) {
      if (k.startsWith(prefix)) {
        this.data.delete(k);
        n++;
      }
    }
    return n;
  }

  clear(): void {
    this.data.clear();
  }

  purgeExpired(): number {
    const now = this.clock.now();
    let n = 0;
    for (const [k, e] of [...this.data.entries()]) {
      if (now >= e.expiresAt) {
        this.data.delete(k);
        n++;
      }
    }
    this.expirations += n;
    return n;
  }

  get size(): number {
    return this.data.size;
  }

  stats(): CacheStats {
    return { hits: this.hits, misses: this.misses, evictions: this.evictions, expirations: this.expirations, size: this.data.size, maxSize: this.maxSize };
  }

  /** Single-flight: concurrent misses for one key share one factory call. Rejections are not cached. */
  async getOrSet(key: string, factory: () => Promise<V>, ttlMs?: number): Promise<V> {
    const hit = this.lookup(key);
    if (hit) {
      this.hits++;
      return hit.value;
    }
    const pending = this.inflight.get(key);
    if (pending) return pending;
    this.misses++;
    const p = (async () => {
      try {
        const value = await factory();
        this.set(key, value, ttlMs);
        return value;
      } finally {
        this.inflight.delete(key);
      }
    })();
    this.inflight.set(key, p);
    return p;
  }

  /** @internal */
  get inflightCount(): number {
    return this.inflight.size;
  }
}
