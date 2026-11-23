"""Test helpers: record spans, metrics and logs in memory.

::

    from tgzr.libs.telemetry.testing import capture

    def test_one_trace():
        with capture() as captured:
            handle_command(...)          # code using get_tracer()/get_meter()
        spans = captured.spans
        assert {s.context.trace_id for s in spans} == {spans[0].context.trace_id}

``capture()`` installs an in-memory setup for the duration of the block (tracers
and instruments created at import time with :func:`~tgzr.libs.telemetry.get_tracer`
and :func:`~tgzr.libs.telemetry.get_meter` follow it), then restores the previous
setup. It ignores ``OTEL_EXPORTER_OTLP_ENDPOINT``: nothing leaves the process.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry.sdk._logs import ReadableLogRecord
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, Metric, MetricsData
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from tgzr.libs.telemetry._setup import Telemetry, _install, _restore, setup_telemetry
from tgzr.libs.telemetry.settings import TelemetrySettings


class Captured:
    """What a :func:`capture` block recorded."""

    def __init__(
        self,
        telemetry: Telemetry,
        span_exporter: InMemorySpanExporter,
        metric_reader: InMemoryMetricReader,
        log_exporter: InMemoryLogRecordExporter,
    ) -> None:
        self.telemetry = telemetry
        self.span_exporter = span_exporter
        self.metric_reader = metric_reader
        self.log_exporter = log_exporter

    @property
    def spans(self) -> list[ReadableSpan]:
        """Finished spans, in the order they ended."""
        return list(self.span_exporter.get_finished_spans())

    def span(self, name: str) -> ReadableSpan:
        """The one finished span called ``name`` (AssertionError if none or several)."""
        found = [s for s in self.spans if s.name == name]
        assert len(found) == 1, f"expected one span {name!r}, found {len(found)}: {[s.name for s in self.spans]}"
        return found[0]

    def metrics_data(self) -> MetricsData | None:
        """Collect now (cumulative since the block started)."""
        return self.metric_reader.get_metrics_data()

    def metric(self, name: str) -> Metric | None:
        """The collected metric called ``name``, or None if it recorded nothing."""
        data = self.metrics_data()
        if data is None:
            return None
        for resource_metrics in data.resource_metrics:
            for scope_metrics in resource_metrics.scope_metrics:
                for metric in scope_metrics.metrics:
                    if metric.name == name:
                        return metric
        return None

    @property
    def logs(self) -> list[ReadableLogRecord]:
        """Log records that reached the OpenTelemetry log bridge."""
        return list(self.log_exporter.get_finished_logs())


@contextmanager
def capture(
    service_name: str = "tgzr.test",
    *,
    service_version: str | None = None,
    org_url: str | None = None,
    log_level: int | None = logging.DEBUG,
) -> Iterator[Captured]:
    """Install an in-memory telemetry setup for the block and yield what it records.

    ``log_level`` lowers the root logger's level for the block (restored after) so
    that log records reach the bridge; pass None to leave it alone.
    """
    spans = InMemorySpanExporter()
    reader = InMemoryMetricReader()
    logs = InMemoryLogRecordExporter()
    telemetry = setup_telemetry(
        service_name,
        TelemetrySettings(otlp_endpoint=None, sdk_disabled=False, metrics_enabled=False),
        service_version=service_version,
        org_url=org_url,
        span_exporters=[spans],
        metric_readers=[reader],
        log_exporters=[logs],
        install=False,
    )
    root = logging.getLogger()
    old_level = root.level
    previous = _install(telemetry)
    if log_level is not None:
        root.setLevel(log_level)
    try:
        yield Captured(telemetry, spans, reader, logs)
    finally:
        root.setLevel(old_level)
        _restore(previous)
        telemetry.shutdown()
