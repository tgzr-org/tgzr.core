from __future__ import annotations

import io
import json
import logging
import sys

import pytest
from opentelemetry import trace
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from tgzr.libs.telemetry import (
    JsonLogFormatter,
    TelemetryConfigError,
    TelemetrySettings,
    context_from_traceparent,
    current_telemetry,
    current_traceparent,
    extract_env,
    get_meter,
    get_tracer,
    inject_env,
    link_from_traceparent,
    package_version,
    setup_telemetry,
)
from tgzr.libs.telemetry.testing import capture

# Created at import time, before any setup: must follow every later setup.
MODULE_TRACER = get_tracer("tests.telemetry")
MODULE_COUNTER = get_meter("tests.telemetry").create_counter("tests.counter")

TP = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def _span_names(exporter: InMemorySpanExporter) -> list[str]:
    return [s.name for s in exporter.get_finished_spans()]


# -- setup ----------------------------------------------------------------------


def test_setup_without_endpoint_exports_nothing():
    telemetry = setup_telemetry("tgzr.test")
    assert telemetry.exporting is False
    assert telemetry.log_handler is None
    assert telemetry not in logging.getLogger().handlers
    with get_tracer("t").start_as_current_span("s") as span:
        assert span.get_span_context().is_valid  # spans exist (trace ids for logs), nobody exports them


def test_settings_resolution(monkeypatch: pytest.MonkeyPatch, tmp_path):
    assert TelemetrySettings().otlp_endpoint is None
    (tmp_path / ".env").write_text("OTEL_EXPORTER_OTLP_ENDPOINT=http://dotenv:4318\n")
    assert TelemetrySettings().otlp_endpoint == "http://dotenv:4318"
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://env:4318")
    monkeypatch.setenv("TGZR_TELEMETRY_METRICS_ENABLED", "1")
    settings = TelemetrySettings()
    assert settings.otlp_endpoint == "http://env:4318"
    assert settings.metrics_enabled is True
    assert TelemetrySettings(otlp_endpoint=None).otlp_endpoint is None


def test_spans_carry_resource_attributes():
    spans = InMemorySpanExporter()
    setup_telemetry("tgzr.org", org_url="https://org.example", span_exporters=[spans])
    with get_tracer("t").start_as_current_span("hello"):
        pass
    (span,) = spans.get_finished_spans()
    attrs = span.resource.attributes
    assert attrs["service.name"] == "tgzr.org"
    assert attrs["service.version"] == package_version()
    assert attrs["tgzr.org.url"] == "https://org.example"


def test_explicit_version_and_no_org_url():
    telemetry = setup_telemetry("tgzr.agent", service_version="9.9.9", install=False)
    assert telemetry.resource.attributes["service.version"] == "9.9.9"
    assert "tgzr.org.url" not in telemetry.resource.attributes
    assert current_telemetry() is None
    telemetry.shutdown()


def test_setup_twice_is_safe():
    first = setup_telemetry("tgzr.test")
    assert setup_telemetry("tgzr.test") is first  # same arguments: same setup

    spans = InMemorySpanExporter()
    second = setup_telemetry("tgzr.test", span_exporters=[spans])
    assert second is not first and current_telemetry() is second
    with MODULE_TRACER.start_as_current_span("import-time tracer"):
        pass
    with trace.get_tracer("global").start_as_current_span("global tracer"):
        pass
    assert _span_names(spans) == ["import-time tracer", "global tracer"]

    third_spans = InMemorySpanExporter()
    setup_telemetry("tgzr.test", span_exporters=[third_spans])
    with MODULE_TRACER.start_as_current_span("after third"):
        pass
    assert _span_names(third_spans) == ["after third"]
    assert "after third" not in _span_names(spans)


def test_instruments_follow_the_setup():
    reader = InMemoryMetricReader()
    setup_telemetry("tgzr.test", metric_readers=[reader])
    MODULE_COUNTER.add(3, {"k": "v"})
    data = reader.get_metrics_data()
    assert data is not None
    (point,) = [
        p
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for m in sm.metrics
        if m.name == "tests.counter"
        for p in m.data.data_points
    ]
    assert point.value == 3  # type: ignore[union-attr]


def test_sdk_disabled_ignores_exporters():
    spans = InMemorySpanExporter()
    telemetry = setup_telemetry("tgzr.test", TelemetrySettings(sdk_disabled=True), span_exporters=[spans])
    with get_tracer("t").start_as_current_span("s"):
        pass
    assert telemetry.exporting is False
    assert spans.get_finished_spans() == ()


# -- OTLP and Prometheus ----------------------------------------------------------


def test_missing_otlp_extra_names_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http._log_exporter", None)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    with pytest.raises(TelemetryConfigError, match=r"tgzr\.libs\.telemetry\[otlp\]"):
        setup_telemetry("tgzr.test")
    assert current_telemetry() is None


def test_otlp_endpoint_configures_exporters(monkeypatch: pytest.MonkeyPatch):
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    telemetry = setup_telemetry("tgzr.test", install=False)
    assert telemetry.exporting is True
    assert telemetry.log_handler is not None
    # shutdown flushes to an unreachable port: keep it quick
    telemetry.tracer_provider.shutdown = lambda: None  # type: ignore[method-assign]
    telemetry.meter_provider.shutdown = lambda *a, **k: None  # type: ignore[method-assign]
    telemetry.logger_provider.shutdown = lambda: None  # type: ignore[method-assign]
    telemetry.shutdown()


def test_metrics_text_without_prometheus_is_explicit():
    telemetry = setup_telemetry("tgzr.test")
    with pytest.raises(TelemetryConfigError, match="TGZR_TELEMETRY_METRICS_ENABLED"):
        telemetry.metrics_text()


def test_prometheus_text():
    pytest.importorskip("opentelemetry.exporter.prometheus")
    telemetry = setup_telemetry("tgzr.org", TelemetrySettings(metrics_enabled=True))
    get_meter("tests").create_counter("tgzr.idempotency.replays").add(2)
    text = telemetry.metrics_text()
    assert "tgzr_idempotency_replays" in text


# -- trace context ------------------------------------------------------------------


def test_traceparent_round_trip():
    with capture() as captured:
        tracer = get_tracer("t")
        with tracer.start_as_current_span("command") as command:
            tp = current_traceparent()
        assert tp is not None
        assert current_traceparent() is None  # outside the span
        with tracer.start_as_current_span("follow", context=context_from_traceparent(tp)) as follow:
            pass
    assert follow.get_span_context().trace_id == command.get_span_context().trace_id
    assert captured.span("follow").parent is not None
    assert captured.span("follow").parent.span_id == command.get_span_context().span_id  # type: ignore[union-attr]


def test_bad_traceparent_starts_a_new_root():
    with capture() as captured:
        tracer = get_tracer("t")
        with tracer.start_as_current_span("outer"):
            with tracer.start_as_current_span("x", context=context_from_traceparent("garbage")):
                pass
            with tracer.start_as_current_span("y", context=context_from_traceparent(None)):
                pass
    assert captured.span("x").parent is None
    assert captured.span("y").parent is None


def test_link_from_traceparent():
    link = link_from_traceparent(TP, {"tgzr.position": 12})
    assert link is not None
    assert trace.format_trace_id(link.context.trace_id) == "0af7651916cd43dd8448eb211c80319c"
    assert link.attributes == {"tgzr.position": 12}
    assert link_from_traceparent(None) is None
    assert link_from_traceparent("00-bad") is None

    with capture() as captured:
        with get_tracer("t").start_as_current_span("tgzr.follow projections", links=[link]):
            pass
    (recorded,) = captured.span("tgzr.follow projections").links
    assert recorded.context.span_id == int("b7ad6b7169203331", 16)


def test_env_inject_extract():
    with capture():
        with get_tracer("t").start_as_current_span("tgzr.run") as span:
            env = inject_env({"PATH": "x", "TRACEPARENT": "stale"})
        assert env["PATH"] == "x"
        assert env["TRACEPARENT"] == current_traceparent(trace.set_span_in_context(span))
        child_ctx = trace.get_current_span(extract_env(env)).get_span_context()
        assert child_ctx.trace_id == span.get_span_context().trace_id
        assert child_ctx.is_remote
    # outside any span, a stale value is removed
    assert "TRACEPARENT" not in inject_env({"TRACEPARENT": TP})
    assert not trace.get_current_span(extract_env({})).get_span_context().is_valid


def test_extract_env_reads_os_environ(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TRACEPARENT", TP)
    ctx = trace.get_current_span(extract_env()).get_span_context()
    assert trace.format_span_id(ctx.span_id) == "b7ad6b7169203331"


# -- logs ---------------------------------------------------------------------------


def _json_logger(stream: io.StringIO) -> logging.Logger:
    logger = logging.getLogger("tests.telemetry.json")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    logger.handlers = [handler]
    return logger


def test_json_formatter_includes_trace_ids():
    stream = io.StringIO()
    logger = _json_logger(stream)
    with capture():
        with get_tracer("t").start_as_current_span("s") as span:
            logger.info("appended %d events", 3, extra={"position": 42})
    line = json.loads(stream.getvalue())
    assert line["message"] == "appended 3 events"
    assert line["level"] == "INFO"
    assert line["logger"] == "tests.telemetry.json"
    assert line["position"] == 42
    assert line["trace_id"] == trace.format_trace_id(span.get_span_context().trace_id)
    assert line["span_id"] == trace.format_span_id(span.get_span_context().span_id)


def test_json_formatter_outside_a_span_and_exceptions():
    stream = io.StringIO()
    logger = _json_logger(stream)
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    line = json.loads(stream.getvalue())
    assert "trace_id" not in line
    assert "ValueError: boom" in line["exc"]


def test_log_bridge_records_with_trace_context():
    with capture() as captured:
        with get_tracer("t").start_as_current_span("s") as span:
            logging.getLogger("tests.bridge").info("hello", extra={"aggregate": "job"})
        logging.getLogger("opentelemetry.sdk").warning("never bridged")
    (record,) = [r for r in captured.logs if r.log_record.body == "hello"]
    assert record.log_record.attributes is not None
    assert record.log_record.attributes["aggregate"] == "job"
    assert record.log_record.trace_id == span.get_span_context().trace_id
    assert all(r.log_record.body != "never bridged" for r in captured.logs)
    assert captured.telemetry.log_handler not in logging.getLogger().handlers


def test_capture_restores_the_previous_setup():
    spans = InMemorySpanExporter()
    outer = setup_telemetry("tgzr.test", span_exporters=[spans])
    with capture() as captured:
        with MODULE_TRACER.start_as_current_span("inside"):
            pass
        MODULE_COUNTER.add(1)
        metric = captured.metric("tests.counter")
        assert metric is not None
    assert current_telemetry() is outer
    with MODULE_TRACER.start_as_current_span("after"):
        pass
    assert _span_names(spans) == ["after"]
    assert [s.name for s in captured.spans] == ["inside"]
