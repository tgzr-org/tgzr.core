"""Continue the event's trace for a rule (observability.md, "SSE delivery to a reactor").

``opentelemetry-api`` is optional. When it is importable and the event carries a
``traceparent``, the rule runs inside the event's trace context: with an
OpenTelemetry SDK configured (``tgzr.libs.telemetry.setup_telemetry``), a
consumer span ``reactor <name>.<rule>`` is a child of the event's span; without
one, the event's context is simply made current. Either way the commands the
rule sends carry that trace in ``traceparent`` (``OrgSession`` injects the
current context), so one trace covers the cause and the reaction.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

__all__ = ["rule_trace"]

try:
    from opentelemetry import context as _otel_context
    from opentelemetry import propagate as _otel_propagate
    from opentelemetry import trace as _otel_trace
except ImportError:  # pragma: no cover - optional
    _otel_context = None
    _otel_propagate = None
    _otel_trace = None


@contextmanager
def rule_trace(traceparent: str | None, span_name: str, attributes: dict[str, str | int]) -> Iterator[None]:
    """Run the block in the trace of ``traceparent`` (no-op without one or without OpenTelemetry)."""
    if not traceparent or _otel_context is None or _otel_propagate is None or _otel_trace is None:
        yield
        return
    parent = _otel_propagate.extract({"traceparent": traceparent})
    token = _otel_context.attach(parent)
    try:
        tracer = _otel_trace.get_tracer("tgzr.orgs.reactors.sdk")
        span = tracer.start_span(span_name, context=parent, kind=_otel_trace.SpanKind.CONSUMER, attributes=attributes)
        if span.get_span_context().is_valid:
            with _otel_trace.use_span(span, end_on_exit=True, record_exception=True):
                yield
        else:  # no SDK: the event's own context stays current
            yield
    finally:
        _otel_context.detach(token)
