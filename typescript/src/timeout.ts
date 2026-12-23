/**
 * Deadlines and timeouts built on AbortSignal.
 *
 * A timeout aborts the AbortSignal passed to the operation. Work that ignores
 * the signal keeps running in the background; JavaScript cannot forcibly stop
 * a promise. Always forward the signal to fetch, axios, database drivers, etc.
 */
import { SYSTEM_CLOCK, type Clock } from "./clock.js";
import { ConfigurationError, DeadlineExceeded } from "./errors.js";

function validate(ms: number): number {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms <= 0) {
    throw new ConfigurationError("timeout must be a finite number of milliseconds > 0");
  }
  return ms;
}

export class Deadline {
  private constructor(readonly expiresAt: number, private readonly clock: Clock) {}

  static after(ms: number, clock: Clock = SYSTEM_CLOCK): Deadline {
    return new Deadline(clock.now() + validate(ms), clock);
  }

  remaining(): number {
    return Math.max(0, this.expiresAt - this.clock.now());
  }

  expired(): boolean {
    return this.clock.now() >= this.expiresAt;
  }

  check(): void {
    if (this.expired()) throw new DeadlineExceeded("deadline exceeded");
  }

  /** The earlier of this deadline and now + ms. */
  shorten(ms: number): Deadline {
    const other = Deadline.after(ms, this.clock);
    return other.expiresAt < this.expiresAt ? other : this;
  }
}

/** Combine signals: the result aborts when any input aborts. */
export function anySignal(signals: Array<AbortSignal | undefined>): { signal: AbortSignal; dispose: () => void } {
  const controller = new AbortController();
  const cleanups: Array<() => void> = [];
  for (const s of signals) {
    if (!s) continue;
    if (s.aborted) {
      controller.abort(s.reason);
      break;
    }
    const onAbort = (): void => controller.abort(s.reason);
    s.addEventListener("abort", onAbort, { once: true });
    cleanups.push(() => s.removeEventListener("abort", onAbort));
  }
  return { signal: controller.signal, dispose: () => cleanups.forEach((c) => c()) };
}

/**
 * Run `fn(signal)` with a timeout. On timeout the signal is aborted with a
 * {@link DeadlineExceeded} reason and the returned promise rejects with it,
 * even if `fn` ignores the signal. A parent `signal` is honoured.
 */
export async function withTimeout<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  ms: number,
  options: { signal?: AbortSignal } = {},
): Promise<T> {
  validate(ms);
  if (options.signal?.aborted) throw options.signal.reason;
  const controller = new AbortController();
  const { signal, dispose } = anySignal([options.signal, controller.signal]);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      const err = new DeadlineExceeded(`operation timed out after ${ms}ms`);
      controller.abort(err);
      reject(err);
    }, ms);
  });
  const aborted = new Promise<never>((_, reject) => {
    if (signal.aborted) reject(signal.reason);
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
  // Swallow late rejections from the losing promises.
  timeout.catch(() => undefined);
  aborted.catch(() => undefined);
  try {
    return await Promise.race([fn(signal), timeout, aborted]);
  } finally {
    clearTimeout(timer);
    dispose();
  }
}
