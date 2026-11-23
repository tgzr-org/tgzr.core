from __future__ import annotations

import pytest
from tgzr.libs.telemetry import current_telemetry

_OTEL_ENV = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
    "OTEL_SDK_DISABLED",
    "OTEL_TRACES_EXPORTER",
    "OTEL_METRICS_EXPORTER",
    "OTEL_LOGS_EXPORTER",
    "OTEL_RESOURCE_ATTRIBUTES",
    "OTEL_SERVICE_NAME",
    "TGZR_TELEMETRY_METRICS_ENABLED",
    "TRACEPARENT",
    "TRACESTATE",
)


@pytest.fixture(autouse=True)
def clean_telemetry(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """No OTEL_* variable or .env file leaks in; no setup leaks out."""
    for name in _OTEL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    yield
    telemetry = current_telemetry()
    if telemetry is not None:
        telemetry.shutdown()
