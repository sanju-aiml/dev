"""OpenTelemetry adapter (``pip install devguard-toolkit[otel]``).

Forwards DevGuard bus events to an OpenTelemetry counter
``devguard.events`` with ``type`` and ``source`` attributes only, keeping
cardinality bounded.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..observability import Event, EventBus

__all__ = ["OpenTelemetryBridge"]


class OpenTelemetryBridge:
    def __init__(self, bus: EventBus, meter: Any | None = None) -> None:
        if meter is None:
            from opentelemetry import metrics

            meter = metrics.get_meter("devguard")
        self._counter = meter.create_counter("devguard.events", description="DevGuard events")
        self._duration = meter.create_histogram("devguard.duration", unit="s")
        self._unsubscribe: Callable[[], None] = bus.subscribe("*", self._on_event)

    def _on_event(self, event: Event) -> None:
        attrs = {"type": event.type, "source": event.source}
        self._counter.add(1, attrs)
        duration = event.attributes.get("duration")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            self._duration.record(float(duration), {"source": event.source})

    def close(self) -> None:
        self._unsubscribe()
