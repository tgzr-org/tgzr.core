"""``setup_telemetry``: the one OpenTelemetry setup of every tgzr process."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from opentelemetry.metrics import Meter
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor, LogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.trace import Tracer
from tgzr.libs.telemetry import _switch
from tgzr.libs.telemetry.logs import OTelLogHandler
from tgzr.libs.telemetry.settings import TelemetrySettings

ORG_URL_ATTRIBUTE = "tgzr.org.url"
_DISTRIBUTION = "tgzr.libs.telemetry"


class TelemetryConfigError(RuntimeError):
    """The telemetry configuration asks for something this installation cannot do."""


def package_version() -> str:
    """The lockstep tgzr version (this package's), the default ``service.version``."""
    try:
        return version(_DISTRIBUTION)
    except PackageNotFoundError:  # pragma: no cover - running from a plain checkout
        return "0+unknown"


def _import_otlp() -> tuple[Any, Any, Any]:
    try:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter  # pyright: ignore[reportMissingImports]  # optional extra
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter  # pyright: ignore[reportMissingImports]  # optional extra
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # pyright: ignore[reportMissingImports]  # optional extra
    except ImportError as exc:
        raise TelemetryConfigError(
            "OTLP export is configured (OTEL_EXPORTER_OTLP_ENDPOINT) but the OTLP exporter is not "
            "installed. Install the extra: `uv add 'tgzr.libs.telemetry[otlp]'` "
            "(pip: `pip install 'tgzr.libs.telemetry[otlp]'`), or unset OTEL_EXPORTER_OTLP_ENDPOINT."
        ) from exc
    return OTLPSpanExporter, OTLPMetricExporter, OTLPLogExporter


def _signal_endpoint(base: str, signal: str) -> str | None:
    """The per-signal URL, or None when ``OTEL_EXPORTER_OTLP_<SIGNAL>_ENDPOINT`` is set
    (the exporter then reads it itself)."""
    if os.environ.get(f"OTEL_EXPORTER_OTLP_{signal.upper()}_ENDPOINT"):
        return None
    return f"{base.rstrip('/')}/v1/{signal}"


def _prometheus_reader() -> tuple[MetricReader, Any]:
    try:
        from opentelemetry.exporter.prometheus import PrometheusMetricReader  # pyright: ignore[reportMissingImports]  # optional extra
        from prometheus_client import CollectorRegistry  # pyright: ignore[reportMissingImports]  # optional extra
    except ImportError as exc:
        raise TelemetryConfigError(
            "TGZR_TELEMETRY_METRICS_ENABLED is set but the Prometheus exporter is not installed. "
            "Install the extra: `uv add 'tgzr.libs.telemetry[prometheus]'`, or unset TGZR_TELEMETRY_METRICS_ENABLED."
        ) from exc
    registry = CollectorRegistry(auto_describe=True)
    return PrometheusMetricReader(registry=registry), registry


class Telemetry:
    """The SDK providers of one :func:`setup_telemetry` call.

    The providers are always real SDK providers; with no exporter configured
    they record nothing anywhere (spans are created and dropped).
    """

    def __init__(
        self,
        *,
        service_name: str,
        resource: Resource,
        settings: TelemetrySettings,
        tracer_provider: TracerProvider,
        meter_provider: MeterProvider,
        logger_provider: LoggerProvider,
        log_handler: OTelLogHandler | None,
        prometheus_registry: Any,
        exporting: bool,
        key: tuple[Any, ...] | None,
    ) -> None:
        self.service_name = service_name
        self.resource = resource
        self.settings = settings
        self.tracer_provider = tracer_provider
        self.meter_provider = meter_provider
        self.logger_provider = logger_provider
        self.log_handler = log_handler
        self.prometheus_registry = prometheus_registry
        self.exporting = exporting
        """True when at least one exporter or reader is configured."""
        self._key = key
        self._closed = False

    def get_tracer(self, name: str, version: str | None = None) -> Tracer:
        """A tracer bound to this setup's provider (not to the switching global)."""
        return self.tracer_provider.get_tracer(name, version)

    def get_meter(self, name: str, version: str | None = None) -> Meter:
        """A meter bound to this setup's provider (not to the switching global)."""
        return self.meter_provider.get_meter(name, version)

    def metrics_text(self) -> str:
        """The Prometheus text exposition for a ``/metrics`` endpoint.

        Needs ``TGZR_TELEMETRY_METRICS_ENABLED`` (and the ``[prometheus]`` extra).
        Serve it with the content type ``prometheus_client.CONTENT_TYPE_LATEST``.
        """
        if self.prometheus_registry is None:
            raise TelemetryConfigError(
                "Prometheus metrics are off: set TGZR_TELEMETRY_METRICS_ENABLED=1 "
                "(or TelemetrySettings(metrics_enabled=True)) and install tgzr.libs.telemetry[prometheus]."
            )
        from prometheus_client import generate_latest  # pyright: ignore[reportMissingImports]  # optional extra

        return generate_latest(self.prometheus_registry).decode("utf-8")

    def force_flush(self, timeout_millis: int = 30_000) -> None:
        self.tracer_provider.force_flush(timeout_millis)
        self.meter_provider.force_flush(timeout_millis)
        self.logger_provider.force_flush(timeout_millis)

    def shutdown(self) -> None:
        """Flush and stop the exporters; if this setup is current, telemetry becomes a no-op."""
        with _lock:
            if self._closed:
                return
            self._closed = True
            global _current
            if _current is self:
                _deactivate(self)
                _current = None
                _switch.switch_to(None, None)
        self.tracer_provider.shutdown()
        self.meter_provider.shutdown()
        self.logger_provider.shutdown()


_lock = threading.RLock()
_current: Telemetry | None = None


def current_telemetry() -> Telemetry | None:
    """The installed :class:`Telemetry`, or None before ``setup_telemetry``."""
    return _current


def _activate(telemetry: Telemetry) -> None:
    _switch.install_globals()
    _switch.switch_to(telemetry.tracer_provider, telemetry.meter_provider)
    if telemetry.log_handler is not None:
        logging.getLogger().addHandler(telemetry.log_handler)


def _deactivate(telemetry: Telemetry) -> None:
    if telemetry.log_handler is not None:
        logging.getLogger().removeHandler(telemetry.log_handler)


def _install(telemetry: Telemetry) -> Telemetry | None:
    """Make ``telemetry`` current; return the previous one (still running)."""
    global _current
    with _lock:
        previous = _current
        if previous is not None:
            _deactivate(previous)
        _current = telemetry
        _activate(telemetry)
        return previous


def _restore(previous: Telemetry | None) -> None:
    """Undo :func:`_install`: make ``previous`` current again (or nothing)."""
    global _current
    with _lock:
        if _current is not None:
            _deactivate(_current)
        _current = previous if previous is not None and not previous._closed else None
        if _current is None:
            _switch.switch_to(None, None)
        else:
            _activate(_current)


def setup_telemetry(
    service_name: str,
    settings: TelemetrySettings | None = None,
    *,
    service_version: str | None = None,
    org_url: str | None = None,
    span_exporters: Sequence[SpanExporter] = (),
    metric_readers: Sequence[MetricReader] = (),
    log_exporters: Sequence[LogRecordExporter] = (),
    install: bool = True,
) -> Telemetry:
    """Configure traces, metrics and logs for this process.

    * **Export:** OTLP/HTTP only when ``OTEL_EXPORTER_OTLP_ENDPOINT`` (or
      ``settings.otlp_endpoint``) is set, otherwise no exporter at all. Needs the
      ``[otlp]`` extra; a missing extra raises :class:`TelemetryConfigError`.
    * **Explicit exporters** (tests, tools): ``span_exporters`` and ``log_exporters``
      get a synchronous processor, ``metric_readers`` are added as given. They are
      used in addition to OTLP and are never shared between two setups.
    * **Resource:** ``service.name``, ``service.version`` (default: the lockstep
      version), ``tgzr.org.url`` when given, plus ``OTEL_RESOURCE_ATTRIBUTES``.
      Never put user emails or names in a resource.
    * **Globals:** with ``install=True`` (default) the setup becomes current: the
      OpenTelemetry global tracer and meter providers (switching providers, set once
      per process) forward to it, :func:`get_tracer`/:func:`get_meter` follow it, and
      when logs are exported the log bridge is attached to the root logger. A
      previous current setup is shut down. ``install=False`` touches no global.
    * **Idempotent:** calling again with the same arguments (and no explicit
      exporters) returns the current :class:`Telemetry` unchanged.
    """
    settings = settings if settings is not None else TelemetrySettings()
    version_ = service_version or package_version()
    endpoint = (settings.otlp_endpoint or "").strip() or None
    explicit = bool(span_exporters or metric_readers or log_exporters)
    key = None if explicit else (service_name, version_, org_url, settings.model_dump_json())

    with _lock:
        if install and key is not None and _current is not None and _current._key == key and not _current._closed:
            return _current

        attributes: dict[str, str] = {"service.name": service_name, "service.version": version_}
        if org_url:
            attributes[ORG_URL_ATTRIBUTE] = org_url
        resource = Resource.create(attributes)

        tracer_provider = TracerProvider(resource=resource)
        logger_provider = LoggerProvider(resource=resource)
        readers: list[MetricReader] = []
        prometheus_registry: Any = None
        has_logs = has_spans = False

        if not settings.sdk_disabled:
            for exporter in span_exporters:
                tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
                has_spans = True
            for exporter in log_exporters:
                logger_provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
                has_logs = True
            readers.extend(metric_readers)

            if endpoint is not None:
                span_cls, metric_cls, log_cls = _import_otlp()
                if settings.traces_exporter == "otlp":
                    tracer_provider.add_span_processor(
                        BatchSpanProcessor(span_cls(endpoint=_signal_endpoint(endpoint, "traces")))
                    )
                    has_spans = True
                if settings.metrics_exporter == "otlp":
                    readers.append(
                        PeriodicExportingMetricReader(metric_cls(endpoint=_signal_endpoint(endpoint, "metrics")))
                    )
                if settings.logs_exporter == "otlp":
                    logger_provider.add_log_record_processor(
                        BatchLogRecordProcessor(log_cls(endpoint=_signal_endpoint(endpoint, "logs")))
                    )
                    has_logs = True

            if settings.metrics_enabled:
                reader, prometheus_registry = _prometheus_reader()
                readers.append(reader)

        meter_provider = MeterProvider(metric_readers=readers, resource=resource)
        exporting = has_spans or bool(readers) or has_logs
        telemetry = Telemetry(
            service_name=service_name,
            resource=resource,
            settings=settings,
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            logger_provider=logger_provider,
            log_handler=OTelLogHandler(logger_provider) if has_logs else None,
            prometheus_registry=prometheus_registry,
            exporting=exporting,
            key=key,
        )
        if install:
            previous = _install(telemetry)
            if previous is not None:
                previous.shutdown()
        return telemetry


def get_tracer(name: str, version: str | None = None) -> Tracer:
    """A tracer that always uses the current setup (safe to create at import time)."""
    return _switch.SWITCH_TRACER_PROVIDER.get_tracer(name, version)


def get_meter(name: str, version: str | None = None) -> Meter:
    """A meter that always uses the current setup (safe to create at import time).

    Its instruments follow a new setup; values recorded before it are not carried over.
    """
    return _switch.SWITCH_METER_PROVIDER.get_meter(name, version)
