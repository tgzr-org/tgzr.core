"""A small Server-Sent Events parser (WHATWG HTML, "event stream interpretation").

:func:`iter_sse` turns the lines of a ``text/event-stream`` body into
:class:`SseEvent` and :class:`SseComment` items, in order. Comments are
reported (the spec drops them) because the org uses them for checkpoints::

    id: 1288
    event: tasks.Task.Assigned
    data: {"position": 1288, ...}

    : checkpoint 1300

It knows nothing about the org: :class:`tgzr.orgs.connect.OrgSession` gives
the frames their meaning.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

__all__ = ["SseComment", "SseEvent", "iter_sse"]


@dataclass(frozen=True)
class SseEvent:
    """One dispatched event. ``data`` joins its ``data:`` lines with ``\\n``.

    ``id`` is the event's own ``id:`` field, or ``None`` when it had none (the
    spec's "last event id" carries over, but the caller tracks that itself).
    """

    event: str = "message"
    data: str = ""
    id: str | None = None
    retry: int | None = None


@dataclass(frozen=True)
class SseComment:
    """A comment line (``: text``), without the colon and the leading space."""

    text: str


def _field(line: str) -> tuple[str, str]:
    name, sep, value = line.partition(":")
    if not sep:
        return line, ""
    return name, value[1:] if value.startswith(" ") else value


def iter_sse(lines: Iterable[str]) -> Iterator[SseEvent | SseComment]:
    """Parse ``lines`` (without their line endings, as ``httpx.Response.iter_lines()``
    gives them) into events and comments.

    An event is dispatched at an empty line if it had a ``data:`` or an
    ``event:`` field. An unfinished event at the end of the input is dropped,
    as the spec requires (the connection was cut in the middle of it).
    """
    event: str | None = None
    data: list[str] = []
    event_id: str | None = None
    retry: int | None = None
    seen = False
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            if seen:
                yield SseEvent(event=event or "message", data="\n".join(data), id=event_id, retry=retry)
            event, data, event_id, retry, seen = None, [], None, None, False
            continue
        if line.startswith(":"):
            text = line[1:]
            yield SseComment(text[1:] if text.startswith(" ") else text)
            continue
        name, value = _field(line)
        if name == "data":
            data.append(value)
            seen = True
        elif name == "event":
            event = value
            seen = True
        elif name == "id":
            if "\0" not in value:
                event_id = value
        elif name == "retry":
            if value.isdigit():
                retry = int(value)
        # Unknown fields are ignored (spec).
