"""The one OpenTelemetry setup shared by every tgzr process (V3-D28, observability.md).

* :func:`setup_telemetry` / :class:`Telemetry` / :class:`TelemetrySettings`: traces,
  metrics and logs; OTLP export only when configured, otherwise nothing is exported.
* :func:`get_tracer`, :func:`get_meter`: follow the current setup.
* :mod:`.context`: W3C ``traceparent`` stored on events, links, child-process env.
* :mod:`.logs`: :class:`JsonLogFormatter` (with trace ids) and the log bridge.
* :mod:`.testing`: :func:`~tgzr.libs.telemetry.testing.capture` for tests.
"""

from tgzr.libs.telemetry._setup import (
    ORG_URL_ATTRIBUTE,
    Telemetry,
    TelemetryConfigError,
    current_telemetry,
    get_meter,
    get_tracer,
    package_version,
    setup_telemetry,
)
from tgzr.libs.telemetry.context import (
    TRACEPARENT_ENV,
    TRACESTATE_ENV,
    context_from_traceparent,
    current_traceparent,
    extract_env,
    inject_env,
    link_from_traceparent,
)
from tgzr.libs.telemetry.logs import JsonLogFormatter, OTelLogHandler, current_trace_ids, json_log_handler
from tgzr.libs.telemetry.settings import TelemetrySettings

__all__ = [
    "ORG_URL_ATTRIBUTE",
    "TRACEPARENT_ENV",
    "TRACESTATE_ENV",
    "JsonLogFormatter",
    "OTelLogHandler",
    "Telemetry",
    "TelemetryConfigError",
    "TelemetrySettings",
    "context_from_traceparent",
    "current_telemetry",
    "current_trace_ids",
    "current_traceparent",
    "extract_env",
    "get_meter",
    "get_tracer",
    "inject_env",
    "json_log_handler",
    "link_from_traceparent",
    "package_version",
    "setup_telemetry",
]
