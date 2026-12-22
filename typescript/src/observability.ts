/** Non-global event bus and bounded in-memory metrics. */
import { ConfigurationError } from "./errors.js";

export type AttrValue = string | number | boolean;

export interface DevGuardEvent {
  readonly type: string;
  readonly source: string;
  readonly attributes: Readonly<Record<string, AttrValue>>;
  readonly timestamp: number;
}

export type Handler = (event: DevGuardEvent) => void;

const MAX_ATTR_LEN = 256;

function sanitize(value: AttrValue): AttrValue {
  if (typeof value !== "string") return value;
  // Replace control characters so attributes cannot forge log lines.
  // eslint-disable-next-line no-control-regex
  return value.replace(/[\u0000-\u001f\u007f-\u009f]/g, "?").slice(0, MAX_ATTR_LEN);
}

export function makeEvent(type: string, source: string, attributes: Record<string, AttrValue> = {}): DevGuardEvent {
  const clean: Record<string, AttrValue> = {};
  for (const [k, v] of Object.entries(attributes)) clean[k.slice(0, 64)] = sanitize(v);
  return Object.freeze({ type, source, attributes: Object.freeze(clean), timestamp: Date.now() });
}

export interface EventBusOptions {
  onHandlerError?: (event: DevGuardEvent, error: unknown) => void;
  maxHandlers?: number;
}

export class EventBus {
  private readonly handlers = new Map<string, Handler[]>();
  private readonly onHandlerError: EventBusOptions["onHandlerError"];
  private readonly maxHandlers: number;
  handlerErrors = 0;

  constructor(options: EventBusOptions = {}) {
    this.onHandlerError = options.onHandlerError;
    this.maxHandlers = options.maxHandlers ?? 256;
  }

  /** Subscribe to `type` (`"*"` for all). Returns an unsubscribe function. */
  subscribe(type: string, handler: Handler): () => void {
    let total = 0;
    for (const list of this.handlers.values()) total += list.length;
    if (total >= this.maxHandlers) throw new ConfigurationError("too many event handlers registered");
    const list = this.handlers.get(type) ?? [];
    list.push(handler);
    this.handlers.set(type, list);
    return () => {
      const current = this.handlers.get(type);
      if (!current) return;
      const i = current.indexOf(handler);
      if (i >= 0) current.splice(i, 1);
    };
  }

  emit(event: DevGuardEvent): void {
    const targets = [...(this.handlers.get(event.type) ?? []), ...(this.handlers.get("*") ?? [])];
    for (const handler of targets) {
      try {
        handler(event);
      } catch (err) {
        this.handlerErrors++;
        try {
          this.onHandlerError?.(event, err);
        } catch {
          /* reporting must never break the caller */
        }
      }
    }
  }

  publish(type: string, source: string, attributes: Record<string, AttrValue> = {}): void {
    this.emit(makeEvent(type, source, attributes));
  }
}

/** @internal */
export function emit(bus: EventBus | undefined, type: string, source: string, attrs: Record<string, AttrValue> = {}): void {
  if (bus) bus.publish(type, source, attrs);
}

type Labels = Readonly<Record<string, string>>;

function seriesKey(name: string, labels: Labels | undefined): string {
  const entries = Object.entries(labels ?? {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return JSON.stringify([name, entries]);
}

export const DEFAULT_BUCKETS: readonly number[] = [0.5, 1, 2.5, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000];

interface Histogram {
  counts: number[];
  sum: number;
  count: number;
}

/** Bounded counters, gauges and histograms. Durations are in milliseconds. */
export class InMemoryMetrics {
  private readonly counters = new Map<string, number>();
  private readonly gauges = new Map<string, number>();
  private readonly hists = new Map<string, Histogram>();
  private readonly buckets: readonly number[];
  droppedSeries = 0;

  constructor(private readonly maxSeries = 1000, buckets: readonly number[] = DEFAULT_BUCKETS) {
    if (!(maxSeries > 0)) throw new ConfigurationError("maxSeries must be positive");
    this.buckets = [...buckets].sort((a, b) => a - b);
  }

  private admit(store: Map<string, unknown>, key: string): boolean {
    if (store.has(key)) return true;
    if (this.counters.size + this.gauges.size + this.hists.size >= this.maxSeries) {
      this.droppedSeries++;
      return false;
    }
    return true;
  }

  increment(name: string, value = 1, labels?: Labels): void {
    const k = seriesKey(name, labels);
    if (this.admit(this.counters, k)) this.counters.set(k, (this.counters.get(k) ?? 0) + value);
  }

  setGauge(name: string, value: number, labels?: Labels): void {
    const k = seriesKey(name, labels);
    if (this.admit(this.gauges, k)) this.gauges.set(k, value);
  }

  observe(name: string, value: number, labels?: Labels): void {
    const k = seriesKey(name, labels);
    if (!this.admit(this.hists, k)) return;
    let h = this.hists.get(k);
    if (!h) {
      h = { counts: new Array<number>(this.buckets.length + 1).fill(0), sum: 0, count: 0 };
      this.hists.set(k, h);
    }
    let i = this.buckets.findIndex((b) => value <= b);
    if (i < 0) i = this.buckets.length;
    h.counts[i] = (h.counts[i] ?? 0) + 1;
    h.sum += value;
    h.count++;
  }

  counter(name: string, labels?: Labels): number {
    return this.counters.get(seriesKey(name, labels)) ?? 0;
  }

  gauge(name: string, labels?: Labels): number | undefined {
    return this.gauges.get(seriesKey(name, labels));
  }

  histogram(name: string, labels?: Labels): { count: number; sum: number; counts: number[] } | undefined {
    const h = this.hists.get(seriesKey(name, labels));
    return h ? { count: h.count, sum: h.sum, counts: [...h.counts] } : undefined;
  }

  seriesCount(): number {
    return this.counters.size + this.gauges.size + this.hists.size;
  }
}

/** Converts bus events into `devguard_events_total{type,source}`; attributes never become labels. */
export class MetricsRecorder {
  private readonly unsubscribe: () => void;

  constructor(bus: EventBus, readonly metrics: InMemoryMetrics) {
    this.unsubscribe = bus.subscribe("*", (e) => {
      metrics.increment("devguard_events_total", 1, { type: e.type, source: e.source });
      const d = e.attributes["durationMs"];
      if (typeof d === "number") metrics.observe("devguard_duration_ms", d, { source: e.source });
    });
  }

  close(): void {
    this.unsubscribe();
  }
}
