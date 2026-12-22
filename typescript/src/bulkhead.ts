/** Concurrency limiting with a bounded wait queue (backpressure). */
import { BulkheadFull, ConfigurationError } from "./errors.js";
import { emit, type EventBus } from "./observability.js";

export interface BulkheadOptions {
  maxQueue?: number;
  maxWaitMs?: number;
  name?: string;
  events?: EventBus;
}

export class Bulkhead {
  readonly maxQueue: number;
  readonly maxWaitMs: number;
  readonly name: string;
  private readonly events: EventBus | undefined;
  private running = 0;
  private readonly queue: Array<{ resolve: () => void; timer: ReturnType<typeof setTimeout> | undefined }> = [];

  constructor(readonly maxConcurrent: number, options: BulkheadOptions = {}) {
    this.maxQueue = options.maxQueue ?? 0;
    this.maxWaitMs = options.maxWaitMs ?? 0;
    this.name = options.name ?? "bulkhead";
    this.events = options.events;
    if (!Number.isInteger(maxConcurrent) || maxConcurrent < 1) throw new ConfigurationError("maxConcurrent must be an integer >= 1");
    if (!Number.isInteger(this.maxQueue) || this.maxQueue < 0) throw new ConfigurationError("maxQueue must be an integer >= 0");
    if (!(this.maxWaitMs >= 0)) throw new ConfigurationError("maxWaitMs must be >= 0");
  }

  get active(): number {
    return this.running;
  }

  get queued(): number {
    return this.queue.length;
  }

  private reject(): BulkheadFull {
    emit(this.events, "bulkhead.rejected", this.name);
    return new BulkheadFull(this.name, this.maxConcurrent);
  }

  private async enter(): Promise<void> {
    if (this.running < this.maxConcurrent) {
      this.running++;
      return;
    }
    if (this.queue.length >= this.maxQueue || this.maxWaitMs === 0) throw this.reject();
    await new Promise<void>((resolve, reject) => {
      const slot: { resolve: () => void; timer: ReturnType<typeof setTimeout> | undefined } = { resolve, timer: undefined };
      slot.timer = setTimeout(() => {
        const i = this.queue.indexOf(slot);
        if (i >= 0) this.queue.splice(i, 1);
        reject(this.reject());
      }, this.maxWaitMs);
      this.queue.push(slot);
    });
  }

  private leave(): void {
    const next = this.queue.shift();
    if (next) {
      clearTimeout(next.timer);
      next.resolve(); // slot is handed over; running count unchanged
    } else {
      this.running--;
    }
  }

  async execute<T>(fn: () => Promise<T>): Promise<T> {
    await this.enter();
    try {
      return await fn();
    } finally {
      this.leave();
    }
  }
}
