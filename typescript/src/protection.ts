/**
 * Request fingerprints, single-flight deduplication and idempotency.
 * See the Python module docs for the shared semantics; this implementation
 * is per process and in memory.
 */
import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { ConfigurationError, IdempotencyConflict, IdempotencyInProgress } from "./errors.js";
import { emit, type EventBus } from "./observability.js";

export const SENSITIVE_HEADERS: ReadonlySet<string> = new Set(["authorization", "cookie", "proxy-authorization", "set-cookie", "x-api-key"]);

export interface FingerprintOptions {
  headers?: Record<string, string | undefined>;
  includeHeaders?: string[];
  /** Caller identity (user/tenant) so two callers never share a fingerprint. */
  scope?: string;
  /** Use HMAC-SHA-256 with this secret. */
  secret?: string | Uint8Array;
}

function field(h: { update(d: Uint8Array): unknown }, data: Uint8Array): void {
  const len = Buffer.alloc(8);
  len.writeBigUInt64BE(BigInt(data.length));
  h.update(len);
  h.update(data);
}

export function fingerprint(method: string, path: string, body?: string | Uint8Array | null, options: FingerprintOptions = {}): string {
  const selected = [...new Set((options.includeHeaders ?? []).map((n) => n.toLowerCase()))].sort();
  if (selected.some((n) => SENSITIVE_HEADERS.has(n))) throw new ConfigurationError("sensitive headers cannot be part of a fingerprint");
  const h = options.secret ? createHmac("sha256", options.secret) : createHash("sha256");
  const enc = (s: string): Uint8Array => Buffer.from(s, "utf8");
  field(h, enc("devguard-fp-v1"));
  field(h, enc(method.toUpperCase()));
  field(h, enc(path));
  field(h, enc(options.scope ?? ""));
  if (body === undefined || body === null) field(h, Uint8Array.of(0));
  else field(h, Buffer.concat([Uint8Array.of(1), typeof body === "string" ? enc(body) : body]));
  const lowered: Record<string, string> = {};
  for (const [k, v] of Object.entries(options.headers ?? {})) if (v !== undefined) lowered[k.toLowerCase()] = v;
  for (const name of selected) {
    field(h, enc(name));
    field(h, enc(lowered[name] ?? ""));
  }
  return h.digest("hex");
}

/** Collapses concurrent calls with the same key into one execution. Nothing is cached afterwards. */
export class SingleFlight<T> {
  private readonly calls = new Map<string, Promise<T>>();

  do(key: string, fn: () => Promise<T>): Promise<T> {
    const existing = this.calls.get(key);
    if (existing) return existing;
    const p = (async () => {
      try {
        return await fn();
      } finally {
        this.calls.delete(key);
      }
    })();
    this.calls.set(key, p);
    return p;
  }

  get inFlight(): number {
    return this.calls.size;
  }
}

export function validateIdempotencyKey(key: string): string {
  if (typeof key !== "string" || key.length < 1 || key.length > 255 || !/^[\x21-\x7e]+$/.test(key)) {
    throw new ConfigurationError("idempotency key must be 1-255 visible ASCII characters");
  }
  return key;
}

interface IdemRecord {
  fingerprint: string;
  status: "in_progress" | "done";
  result: unknown;
  expiresAt: number;
}

export interface IdempotencyStore {
  begin(key: string, fingerprint: string, now: number, ttlMs: number): IdemRecord | undefined;
  complete(key: string, result: unknown, now: number, ttlMs: number): void;
  release(key: string): void;
}

export class MemoryIdempotencyStore implements IdempotencyStore {
  private readonly data = new Map<string, IdemRecord>();

  constructor(readonly maxRecords = 10_000) {
    if (!Number.isInteger(maxRecords) || maxRecords < 1) throw new ConfigurationError("maxRecords must be an integer >= 1");
  }

  begin(key: string, fp: string, now: number, ttlMs: number): IdemRecord | undefined {
    let rec = this.data.get(key);
    if (rec && rec.status === "done" && now >= rec.expiresAt) {
      this.data.delete(key);
      rec = undefined;
    }
    if (rec) return rec;
    this.data.set(key, { fingerprint: fp, status: "in_progress", result: undefined, expiresAt: now + ttlMs });
    if (this.data.size > this.maxRecords) {
      for (const [k, r] of this.data) {
        if (this.data.size <= this.maxRecords) break;
        if (r.status === "done") this.data.delete(k);
      }
    }
    return undefined;
  }

  complete(key: string, result: unknown, now: number, ttlMs: number): void {
    const rec = this.data.get(key);
    if (!rec) return;
    rec.status = "done";
    rec.result = result;
    rec.expiresAt = now + ttlMs;
    this.data.delete(key);
    this.data.set(key, rec);
  }

  release(key: string): void {
    if (this.data.get(key)?.status === "in_progress") this.data.delete(key);
  }

  get size(): number {
    return this.data.size;
  }
}

function sameDigest(a: string, b: string): boolean {
  const x = Buffer.from(a);
  const y = Buffer.from(b);
  return x.length === y.length && timingSafeEqual(x, y);
}

export interface IdempotencyGuardOptions {
  ttlMs?: number;
  store?: IdempotencyStore;
  clock?: Clock;
  name?: string;
  events?: EventBus;
}

/**
 * Same key + same fingerprint replays the stored result; different fingerprint throws
 * IdempotencyConflict; a replay during execution throws IdempotencyInProgress.
 * Failed executions are not stored.
 */
export class IdempotencyGuard {
  readonly ttlMs: number;
  private readonly store: IdempotencyStore;
  private readonly clock: Clock;
  readonly name: string;
  private readonly events: EventBus | undefined;

  constructor(options: IdempotencyGuardOptions = {}) {
    this.ttlMs = options.ttlMs ?? 24 * 3600 * 1000;
    if (!(this.ttlMs > 0)) throw new ConfigurationError("ttlMs must be > 0");
    this.store = options.store ?? new MemoryIdempotencyStore();
    this.clock = options.clock ?? SYSTEM_CLOCK;
    this.name = options.name ?? "idempotency";
    this.events = options.events;
  }

  async execute<T>(key: string, fp: string, fn: () => Promise<T>): Promise<T> {
    validateIdempotencyKey(key);
    const rec = this.store.begin(key, fp, this.clock.now(), this.ttlMs);
    if (rec) {
      if (!sameDigest(rec.fingerprint, fp)) {
        emit(this.events, "idempotency.conflict", this.name);
        throw new IdempotencyConflict("idempotency key reused with a different request");
      }
      if (rec.status === "in_progress") throw new IdempotencyInProgress("a request with this idempotency key is in progress");
      emit(this.events, "idempotency.replayed", this.name);
      return rec.result as T;
    }
    let result: T;
    try {
      result = await fn();
    } catch (err) {
      this.store.release(key);
      throw err;
    }
    this.store.complete(key, result, this.clock.now(), this.ttlMs);
    return result;
  }
}
