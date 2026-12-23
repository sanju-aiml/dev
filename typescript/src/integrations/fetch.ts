/** Wrap global fetch with a Policy. Retries idempotent methods on network errors and 429/502/503/504. */
import type { Policy } from "../policy.js";
import { parseRetryAfter } from "../retry.js";

export const IDEMPOTENT: ReadonlySet<string> = new Set(["GET", "HEAD", "OPTIONS", "PUT", "DELETE"]);
export const DEFAULT_STATUSES: ReadonlySet<number> = new Set([429, 502, 503, 504]);

export class RetryableHttpStatus extends Error {
  /** Milliseconds from the response's Retry-After header, honoured by Retry. */
  readonly retryAfterMs: number | undefined;

  constructor(readonly response: Response) {
    super(`HTTP ${response.status}`);
    this.name = "RetryableHttpStatus";
    this.retryAfterMs = parseRetryAfter(response.headers.get("retry-after"));
  }
}

export interface GuardedFetchOptions {
  fetch?: typeof fetch;
  retryStatuses?: ReadonlySet<number>;
  methods?: ReadonlySet<string>;
}

export function guardedFetch(policy: Policy<[]>, options: GuardedFetchOptions = {}): typeof fetch {
  const base = options.fetch ?? globalThis.fetch;
  const statuses = options.retryStatuses ?? DEFAULT_STATUSES;
  const methods = options.methods ?? IDEMPOTENT;
  return (async (input: Parameters<typeof fetch>[0], init?: RequestInit) => {
    const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (!methods.has(method)) return base(input, init);
    try {
      return await policy.execute(async (signal) => {
        const res = await base(input, { ...init, ...(signal ? { signal } : {}) });
        if (statuses.has(res.status)) throw new RetryableHttpStatus(res);
        return res;
      }, [], init?.signal ? { signal: init.signal } : {});
    } catch (err) {
      const cause = err instanceof RetryableHttpStatus ? err : (err as { cause?: unknown })?.cause;
      if (cause instanceof RetryableHttpStatus) return cause.response;
      throw err;
    }
  }) as typeof fetch;
}
