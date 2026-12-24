"""W3C trace context: store it on events, continue it later, pass it to child processes.

These helpers always speak W3C ``traceparent`` (whatever ``OTEL_PROPAGATORS``
says), because the value is stored in the event log (``events.traceparent``)
and must stay readable by every follower, reactor and native app startup.

* The org stores :func:`current_traceparent` on each appended event.
* A follower links its batch span to the events it handled with
  :func:`link_from_traceparent`; a reactor continues an event's trace with
  :func:`context_from_traceparent`.
* The agent passes the context to a spawned process with :func:`inject_env`;
  the process (a native app's startup) reads it back with :func:`extract_env`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from opentelemetry.util.types import Attributes

TRACEPARENT_ENV = "TRACEPARENT"
TRACESTATE_ENV = "TRACESTATE"

_W3C = TraceContextTextMapPropagator()


def current_traceparent(context: Context | None = None) -> str | None:
    """The ``traceparent`` of the current span (or of ``context``), None outside a valid span."""
    carrier: dict[str, str] = {}
    _W3C.inject(carrier, context=context)
    return carrier.get("traceparent")


def context_from_traceparent(traceparent: str | None, tracestate: str | None = None) -> Context:
    """A context whose parent is the span ``traceparent`` names.

    A missing or malformed value gives an empty context: a span started in it is a
    new root, never a child of whatever happens to be current.
    """
    if not traceparent:
        return Context()
    carrier = {"traceparent": traceparent}
    if tracestate:
        carrier["tracestate"] = tracestate
    return _W3C.extract(carrier, context=Context())


def link_from_traceparent(traceparent: str | None, attributes: Attributes = None) -> Link | None:
    """A span link to the span ``traceparent`` names, None when it is missing or malformed."""
    span_context = trace.get_current_span(context_from_traceparent(traceparent)).get_span_context()
    if not span_context.is_valid:
        return None
    return Link(span_context, attributes)


def inject_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """A copy of ``env`` (default: ``os.environ``) carrying the current trace context.

    Sets ``TRACEPARENT`` (and ``TRACESTATE`` when there is one) for a spawned
    process. Outside a span, stale values are removed so the child does not join
    an unrelated trace.
    """
    result = dict(os.environ if env is None else env)
    carrier: dict[str, str] = {}
    _W3C.inject(carrier)
    for key, env_key in (("traceparent", TRACEPARENT_ENV), ("tracestate", TRACESTATE_ENV)):
        if key in carrier:
            result[env_key] = carrier[key]
        else:
            result.pop(env_key, None)
    return result


def extract_env(env: Mapping[str, str] | None = None) -> Context:
    """The trace context passed by the parent process in ``TRACEPARENT`` (default: ``os.environ``).

    Use it as a span's parent (``tracer.start_as_current_span(name, context=extract_env())``)
    or attach it for the whole bootstrap (``opentelemetry.context.attach(extract_env())``).
    """
    source = os.environ if env is None else env
    return context_from_traceparent(source.get(TRACEPARENT_ENV), source.get(TRACESTATE_ENV))
