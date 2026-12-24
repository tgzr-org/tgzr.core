# tgzr.libs.telemetry

The one OpenTelemetry setup shared by every tgzr process: the org, the agent,
the desktop, org clients, reactors and native apps (V3-D28, the V3
`observability.md` design).

- Traces, metrics and logs through the OpenTelemetry SDK.
- **OTLP export only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.** Otherwise no
  exporter at all, the default: a small studio runs nothing extra.
- W3C trace context helpers to store a `traceparent` on events and continue it in
  followers, reactors and spawned processes.
- JSON log lines with `trace_id` and `span_id`.

## Install

```sh
uv add tgzr.libs.telemetry                 # API, SDK, settings
uv add 'tgzr.libs.telemetry[otlp]'         # + OTLP/HTTP exporter, needed when an endpoint is set
uv add 'tgzr.libs.telemetry[prometheus]'   # + Prometheus text exposition for the org's /metrics
```

## Setup

```python
from tgzr.libs.telemetry import get_meter, get_tracer, setup_telemetry

telemetry = setup_telemetry("tgzr.org", org_url="https://org.example")

tracer = get_tracer(__name__)  # safe at import time, follows the current setup
appended = get_meter(__name__).create_counter("tgzr.append.events")

with tracer.start_as_current_span("tgzr.append"):
    appended.add(3)
```

Service names: `tgzr.org`, `tgzr.agent`, `tgzr.client`, `tgzr.reactor.<name>`,
`tgzr.edge.native_apps.blender`. The resource carries `service.name`, `service.version` (the
lockstep version by default) and `tgzr.org.url` when given. **Never** put user
emails or names in a resource, span, metric or log.

### Global providers

The OpenTelemetry API lets a process set its global providers only once. The
first `setup_telemetry(...)` (with the default `install=True`) sets **switching**
providers as the globals; every tracer, meter and instrument they hand out
forwards to the *current* setup. So:

- calling `setup_telemetry` again with the same arguments returns the same
  `Telemetry`; with different arguments it replaces the current one and shuts it down;
- tracers and instruments created at import time (`get_tracer`, `get_meter`,
  `opentelemetry.trace.get_tracer`, auto-instrumentation) follow the new setup;
  metric values recorded before a switch are not carried over;
- `install=False` builds a `Telemetry` without touching any global: use its own
  `get_tracer`/`get_meter`;
- `telemetry.shutdown()` flushes the exporters; if it was current, telemetry
  becomes a no-op.

The log bridge (`OTelLogHandler`) is attached to the root logger only when logs
are exported. It never changes logger levels or console handlers.

## Configuration

Resolution: flag (constructor keyword) > environment variable > `.env` > default.

| Variable | Field | Default | Effect |
|---|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `otlp_endpoint` | unset | base OTLP/HTTP URL; `/v1/traces`, `/v1/metrics`, `/v1/logs` are added |
| `OTEL_SDK_DISABLED` | `sdk_disabled` | `false` | no exporter, reader or log bridge |
| `OTEL_TRACES_EXPORTER` / `OTEL_METRICS_EXPORTER` / `OTEL_LOGS_EXPORTER` | `*_exporter` | `otlp` | `none` turns one signal's export off |
| `TGZR_TELEMETRY_METRICS_ENABLED` | `metrics_enabled` | `false` | keep a Prometheus reader; `telemetry.metrics_text()` returns the `/metrics` body |

The OTLP exporters read the other standard variables themselves, from the process
environment: `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_EXPORTER_OTLP_<SIGNAL>_ENDPOINT`,
timeouts, `OTEL_METRIC_EXPORT_INTERVAL`, `OTEL_TRACES_SAMPLER`,
`OTEL_RESOURCE_ATTRIBUTES`. An endpoint without the `[otlp]` extra raises
`TelemetryConfigError` naming `tgzr.libs.telemetry[otlp]`.

## Trace context across the event log and processes

```python
from tgzr.libs.telemetry import (
    context_from_traceparent,
    current_traceparent,
    extract_env,
    inject_env,
    link_from_traceparent,
)

event.traceparent = current_traceparent()  # org: on append
links = [l for e in batch if (l := link_from_traceparent(e.traceparent))]
with tracer.start_as_current_span("tgzr.follow projections", links=links):
    ...  # follower

with tracer.start_as_current_span("rule", context=context_from_traceparent(tp)):
    ...  # reactor

subprocess.run(cmd, env=inject_env())  # agent: sets TRACEPARENT
with tracer.start_as_current_span("bootstrap", context=extract_env()):
    ...  # a native app's startup
```

These always use the W3C format, whatever `OTEL_PROPAGATORS` says. A missing or
malformed `traceparent` gives a new root (or no link), never an error.

## Logs

`JsonLogFormatter` writes one JSON object per line: `ts`, `level`, `logger`,
`message`, `trace_id` and `span_id` inside a span, `exc`, and the simple `extra=`
values of the record. `json_log_handler()` returns a stderr handler using it.

**Never log** personal fields, tokens, secrets or payloads; log ids and types only.
Nothing redacts by magic. The org's `/health` access-log filter lives in the org.

## Tests

```python
from tgzr.libs.telemetry.testing import capture

with capture() as captured:
    run_the_command()
assert captured.span("tgzr.append").parent is not None
assert captured.metric("tgzr.append.events") is not None
captured.logs  # records that reached the log bridge
```

`capture()` installs an in-memory setup for the block (ignoring any OTLP
endpoint) and restores the previous setup afterwards.
