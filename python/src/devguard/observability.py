"""Event bus and in-memory metrics.

There is no global bus. Create an :class:`EventBus`, pass it to the components
you want to observe, and subscribe handlers. Handler failures are isolated:
they are counted and reported to ``on_handler_error`` but never propagate into
the protected call.
"""

from __future__ import annotations

import bisect
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Union

__all__ = [
    "Event",
    "EventBus",
    "Handler",
    "InMemoryMetrics",
    "MetricsRecorder",
    "AttrValue",
]

AttrValue = Union[str, int, float, bool]
Handler = Callable[["Event"], None]

_MAX_ATTR_LEN = 256


def _sanitize(value: AttrValue) -> AttrValue:
    """Keep attribute values small and free of control characters (log injection)."""
    if isinstance(value, str):
        cleaned = "".join(ch if ch.isprintable() else "?" for ch in value)
        return cleaned[:_MAX_ATTR_LEN]
    return value


@dataclass(frozen=True)
class Event:
    """A structured, immutable event."""

    type: str
    source: str
    attributes: Mapping[str, AttrValue] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "attributes",
            {str(k)[:64]: _sanitize(v) for k, v in dict(self.attributes).items()},
        )


class EventBus:
    """Thread-safe synchronous publish/subscribe bus."""

    def __init__(
        self,
        on_handler_error: Callable[[Event, BaseException], None] | None = None,
        max_handlers: int = 256,
    ) -> None:
        self._handlers: dict[str, list[Handler]] = {}
        self._lock = threading.Lock()
        self._on_handler_error = on_handler_error
        self._max_handlers = max_handlers
        self.handler_errors = 0
        self.reporter_errors = 0

    def subscribe(self, event_type: str, handler: Handler) -> Callable[[], None]:
        """Subscribe ``handler`` to ``event_type`` (``"*"`` for all). Returns an unsubscribe function."""
        with self._lock:
            total = sum(len(h) for h in self._handlers.values())
            if total >= self._max_handlers:
                from .errors import ConfigurationError

                raise ConfigurationError("too many event handlers registered")
            self._handlers.setdefault(event_type, []).append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(event_type, [])
                if handler in handlers:
                    handlers.remove(handler)

        return unsubscribe

    def emit(self, event: Event) -> None:
        with self._lock:
            handlers = list(self._handlers.get(event.type, ())) + list(self._handlers.get("*", ()))
        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:  # handler isolation is the contract
                with self._lock:
                    self.handler_errors += 1
                if self._on_handler_error is not None:
                    try:
                        self._on_handler_error(event, exc)
                    except Exception:  # never let reporting break the caller
                        self.reporter_errors += 1

    def publish(self, type: str, source: str, **attributes: AttrValue) -> None:
        self.emit(Event(type=type, source=source, attributes=attributes))


def emit(bus: EventBus | None, type: str, source: str, **attributes: AttrValue) -> None:
    """Emit if a bus is configured (internal helper)."""
    if bus is not None:
        bus.publish(type, source, **attributes)


LabelKey = tuple[str, tuple[tuple[str, str], ...]]

DEFAULT_BUCKETS: tuple[float, ...] = (
    0.0005,
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)


@dataclass
class _Histogram:
    buckets: tuple[float, ...]
    counts: list[int]
    total: float = 0.0
    count: int = 0

    def observe(self, value: float) -> None:
        idx = bisect.bisect_left(self.buckets, value)
        self.counts[idx] += 1
        self.total += value
        self.count += 1


class InMemoryMetrics:
    """Bounded in-memory counters, gauges and histograms.

    ``max_series`` caps the number of distinct (name, labels) combinations so
    high-cardinality labels cannot grow memory without bound. Updates for new
    series beyond the cap are dropped and counted in :attr:`dropped_series`.
    """

    def __init__(self, max_series: int = 1000, buckets: Iterable[float] = DEFAULT_BUCKETS) -> None:
        from .errors import ConfigurationError

        if max_series <= 0:
            raise ConfigurationError("max_series must be positive")
        self._buckets = tuple(sorted(buckets))
        self._max = max_series
        self._lock = threading.Lock()
        self._counters: dict[LabelKey, float] = {}
        self._gauges: dict[LabelKey, float] = {}
        self._hists: dict[LabelKey, _Histogram] = {}
        self.dropped_series = 0

    @staticmethod
    def _key(name: str, labels: Mapping[str, str] | None) -> LabelKey:
        return name, tuple(sorted((labels or {}).items()))

    def _series_count(self) -> int:
        return len(self._counters) + len(self._gauges) + len(self._hists)

    def _admit(self, store: Mapping[LabelKey, object], key: LabelKey) -> bool:
        if key in store:
            return True
        if self._series_count() >= self._max:
            self.dropped_series += 1
            return False
        return True

    def increment(self, name: str, value: float = 1.0, labels: Mapping[str, str] | None = None) -> None:
        key = self._key(name, labels)
        with self._lock:
            if self._admit(self._counters, key):
                self._counters[key] = self._counters.get(key, 0.0) + value

    def set_gauge(self, name: str, value: float, labels: Mapping[str, str] | None = None) -> None:
        key = self._key(name, labels)
        with self._lock:
            if self._admit(self._gauges, key):
                self._gauges[key] = value

    def observe(self, name: str, value: float, labels: Mapping[str, str] | None = None) -> None:
        key = self._key(name, labels)
        with self._lock:
            if not self._admit(self._hists, key):
                return
            hist = self._hists.get(key)
            if hist is None:
                hist = _Histogram(self._buckets, [0] * (len(self._buckets) + 1))
                self._hists[key] = hist
            hist.observe(value)

    def counter(self, name: str, labels: Mapping[str, str] | None = None) -> float:
        with self._lock:
            return self._counters.get(self._key(name, labels), 0.0)

    def gauge(self, name: str, labels: Mapping[str, str] | None = None) -> float | None:
        with self._lock:
            return self._gauges.get(self._key(name, labels))

    def histogram(self, name: str, labels: Mapping[str, str] | None = None) -> dict[str, object] | None:
        with self._lock:
            h = self._hists.get(self._key(name, labels))
            if h is None:
                return None
            return {"count": h.count, "sum": h.total, "buckets": h.buckets, "counts": list(h.counts)}

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "counters": {f"{k[0]}{dict(k[1])}": v for k, v in self._counters.items()},
                "gauges": {f"{k[0]}{dict(k[1])}": v for k, v in self._gauges.items()},
                "histograms": {f"{k[0]}{dict(k[1])}": h.count for k, h in self._hists.items()},
                "dropped_series": self.dropped_series,
            }


class MetricsRecorder:
    """Turns bus events into counters ``devguard_events_total{type,source}``.

    Only the event type and source become labels; event attributes are never
    used as labels, which keeps cardinality bounded by the number of components.
    """

    def __init__(self, bus: EventBus, metrics: InMemoryMetrics) -> None:
        self.metrics = metrics
        self._unsubscribe = bus.subscribe("*", self._on_event)

    def _on_event(self, event: Event) -> None:
        self.metrics.increment("devguard_events_total", labels={"type": event.type, "source": event.source})
        duration = event.attributes.get("duration")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            self.metrics.observe(
                "devguard_duration_seconds", float(duration), labels={"source": event.source}
            )

    def close(self) -> None:
        self._unsubscribe()
