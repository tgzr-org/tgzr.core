"""Logs: JSON lines with trace ids, and the bridge from ``logging`` to OpenTelemetry.

**What never goes in a log record** (observability.md, "Logs"): personal fields
(emails, names), tokens, secrets, and event or command payloads. Log ids and
types only. Nothing here redacts by magic: the rule is kept at the call site.
The formatter copies the simple ``extra=`` values of a record (str, int, float,
bool) into the JSON line, so whatever you pass there is written as is.

The org keeps its own ``/health`` access-log filter (``access_log.QuietHealthChecks``);
it is not duplicated here.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import UTC, datetime
from typing import IO, Any

from opentelemetry import trace
from opentelemetry._logs import LoggerProvider, SeverityNumber
from opentelemetry.context import get_current

# Attributes every LogRecord has: not copied as extras.
_RESERVED = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}
_SIMPLE = (str, int, float, bool)


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    return {k: v for k, v in vars(record).items() if k not in _RESERVED and isinstance(v, _SIMPLE)}


def current_trace_ids() -> tuple[str, str] | None:
    """``(trace_id, span_id)`` in hex for the current span, or None outside a recording span."""
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None
    return trace.format_trace_id(ctx.trace_id), trace.format_span_id(ctx.span_id)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line: ``ts``, ``level``, ``logger``, ``message``, ``trace_id``,
    ``span_id`` (inside a span), ``exc`` (with an exception) and the record's simple extras."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        ids = current_trace_ids()
        if ids is not None:
            data["trace_id"], data["span_id"] = ids
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        elif record.exc_text:
            data["exc"] = record.exc_text
        for key, value in _extras(record).items():
            data.setdefault(key, value)
        return json.dumps(data, ensure_ascii=False, default=str)


def json_log_handler(stream: IO[str] | None = None, level: int = logging.NOTSET) -> logging.Handler:
    """A stream handler (stderr by default) writing :class:`JsonLogFormatter` lines.

    Attach it where the application configures logging; ``setup_telemetry`` never
    touches the console handlers.
    """
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(JsonLogFormatter())
    return handler


_SEVERITY = [
    (logging.CRITICAL, SeverityNumber.FATAL, "FATAL"),
    (logging.ERROR, SeverityNumber.ERROR, "ERROR"),
    (logging.WARNING, SeverityNumber.WARN, "WARN"),
    (logging.INFO, SeverityNumber.INFO, "INFO"),
    (logging.DEBUG, SeverityNumber.DEBUG, "DEBUG"),
]


def _severity(levelno: int) -> tuple[SeverityNumber, str]:
    for threshold, number, text in _SEVERITY:
        if levelno >= threshold:
            return number, text
    return SeverityNumber.TRACE, "TRACE"


class OTelLogHandler(logging.Handler):
    """The OpenTelemetry log bridge: emits ``logging`` records to a logger provider.

    ``setup_telemetry`` attaches one to the root logger only when logs are exported
    (OTLP or explicit log exporters). Records from ``opentelemetry.*`` loggers are
    skipped so an exporter error cannot loop back into the export.
    """

    def __init__(self, logger_provider: LoggerProvider, level: int = logging.NOTSET) -> None:
        super().__init__(level)
        self._provider = logger_provider

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("opentelemetry"):
            return
        try:
            number, text = _severity(record.levelno)
            attributes: dict[str, Any] = {
                "code.file.path": record.pathname,
                "code.function.name": record.funcName,
                "code.line.number": record.lineno,
                **_extras(record),
            }
            if record.exc_info and record.exc_info[0] is not None:
                attributes["exception.type"] = record.exc_info[0].__name__
                attributes["exception.stacktrace"] = logging.Formatter().formatException(record.exc_info)
            self._provider.get_logger(record.name).emit(
                timestamp=int(record.created * 1e9),
                observed_timestamp=time.time_ns(),
                context=get_current(),
                severity_number=number,
                severity_text=text,
                body=record.getMessage(),
                attributes=attributes,
            )
        except Exception:
            self.handleError(record)
