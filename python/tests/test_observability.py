import pytest

from devguard import ConfigurationError, Event, EventBus, InMemoryMetrics, MetricsRecorder


def test_subscribe_emit_unsubscribe() -> None:
    bus = EventBus()
    got = []
    unsub = bus.subscribe("a", got.append)
    bus.publish("a", "src", x=1)
    bus.publish("b", "src")
    unsub()
    unsub()  # idempotent
    bus.publish("a", "src")
    assert [e.attributes["x"] for e in got] == [1]


def test_handler_errors_isolated() -> None:
    errors = []
    bus = EventBus(on_handler_error=lambda e, exc: errors.append(type(exc)))
    after = []
    bus.subscribe("*", lambda e: 1 / 0)
    bus.subscribe("*", after.append)
    bus.publish("x", "s")
    assert errors == [ZeroDivisionError] and len(after) == 1 and bus.handler_errors == 1


def test_error_reporter_failure_isolated() -> None:
    def bad_reporter(e, exc):
        raise RuntimeError

    bus = EventBus(on_handler_error=bad_reporter)
    bus.subscribe("*", lambda e: 1 / 0)
    bus.publish("x", "s")
    assert bus.reporter_errors == 1


def test_attribute_sanitization_prevents_log_injection() -> None:
    e = Event("t", "s", {"msg": "line1\nFAKE LOG LINE\r", "long": "x" * 1000})
    assert "\n" not in e.attributes["msg"] and "\r" not in e.attributes["msg"]
    assert len(e.attributes["long"]) == 256


def test_handler_cap() -> None:
    bus = EventBus(max_handlers=2)
    bus.subscribe("a", print)
    bus.subscribe("b", print)
    with pytest.raises(ConfigurationError):
        bus.subscribe("c", print)


def test_metrics_and_cardinality_cap() -> None:
    m = InMemoryMetrics(max_series=3)
    m.increment("c", labels={"k": "1"})
    m.increment("c", 2, labels={"k": "1"})
    m.set_gauge("g", 5)
    m.observe("h", 0.003)
    m.increment("c", labels={"k": "2"})  # 4th series -> dropped
    assert m.counter("c", {"k": "1"}) == 3
    assert m.counter("c", {"k": "2"}) == 0
    assert m.gauge("g") == 5
    h = m.histogram("h")
    assert h is not None and h["count"] == 1
    assert m.dropped_series == 1
    assert m.histogram("none") is None
    assert m.snapshot()["dropped_series"] == 1
    with pytest.raises(ConfigurationError):
        InMemoryMetrics(max_series=0)


def test_recorder_uses_bounded_labels() -> None:
    bus = EventBus()
    m = InMemoryMetrics()
    rec = MetricsRecorder(bus, m)
    for i in range(100):
        bus.publish("retry.attempt_failed", "svc", user=f"u{i}", duration=0.01)
    assert m.counter("devguard_events_total", {"type": "retry.attempt_failed", "source": "svc"}) == 100
    assert m.histogram("devguard_duration_seconds", {"source": "svc"})["count"] == 100
    assert len(m.snapshot()["counters"]) == 1
    rec.close()
    bus.publish("x", "svc")
    assert m.counter("devguard_events_total", {"type": "x", "source": "svc"}) == 0


def test_otel_bridge() -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    from devguard.contrib.otel import OpenTelemetryBridge

    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    bus = EventBus()
    bridge = OpenTelemetryBridge(bus, provider.get_meter("test"))
    bus.publish("circuit.rejected", "pay", duration=0.5)
    data = reader.get_metrics_data()
    names = {m.name for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics}
    assert {"devguard.events", "devguard.duration"} <= names
    bridge.close()
