/** Error hierarchy. Messages never include payloads, caller-supplied keys or other sensitive values. */

export class DevGuardError extends Error {
  constructor(message: string, options?: { cause?: unknown }) {
    super(message, options);
    this.name = new.target.name;
  }
}

export class ConfigurationError extends DevGuardError {}

export class RetryError extends DevGuardError {
  constructor(readonly attempts: number, readonly lastError: unknown) {
    super(`retry attempts exhausted after ${attempts} attempt(s)`, { cause: lastError });
  }
}

export class CircuitOpenError extends DevGuardError {
  constructor(readonly circuit: string, readonly retryAfterMs: number) {
    super(`circuit '${circuit}' is open; retry after ${Math.ceil(retryAfterMs)}ms`);
  }
}

export class RateLimitExceeded extends DevGuardError {
  constructor(readonly retryAfterMs: number, readonly limit: number) {
    super(`rate limit exceeded; retry after ${Math.ceil(retryAfterMs)}ms`);
  }
}

export class DeadlineExceeded extends DevGuardError {}

export class IdempotencyConflict extends DevGuardError {}

export class IdempotencyInProgress extends DevGuardError {}

export class BulkheadFull extends DevGuardError {
  constructor(readonly bulkhead: string, readonly maxConcurrent: number) {
    super(`bulkhead '${bulkhead}' is full (${maxConcurrent} concurrent)`);
  }
}

export class StorageError extends DevGuardError {}

export function isAbortError(err: unknown): boolean {
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    ((err as { name: unknown }).name === "AbortError" || (err as { name: unknown }).name === "TimeoutError")
  );
}
