"""W3C trace context for outgoing requests, when OpenTelemetry is installed.

``opentelemetry-api`` is an optional import, not a dependency: connect runs
inside native apps' interpreters (V3-D61) where every extra package costs. When the
host process has it (the org, reactors with tgzr.libs.telemetry), the
current span's ``traceparent`` (and ``tracestate``, baggage) goes on every
request through the globally configured propagator; otherwise nothing is added.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping

__all__ = ["inject_trace_context"]

_inject: Callable[[MutableMapping[str, str]], None] | None = None
_loaded = False


def _load() -> Callable[[MutableMapping[str, str]], None] | None:
    try:
        from opentelemetry import propagate
    except ImportError:
        return None

    def inject(headers: MutableMapping[str, str]) -> None:
        propagate.inject(headers)

    return inject


def inject_trace_context(headers: MutableMapping[str, str]) -> None:
    """Add the current trace context to ``headers`` (no-op without OpenTelemetry or a span)."""
    global _inject, _loaded
    if not _loaded:
        _inject, _loaded = _load(), True
    if _inject is not None and "traceparent" not in headers:
        _inject(headers)
