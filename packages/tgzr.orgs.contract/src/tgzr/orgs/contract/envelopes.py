"""The command and query envelopes of the org API (V3-D9, api.md).

``POST /commands`` takes a :class:`CommandEnvelope` and answers a
:class:`CommandResult`; ``POST /queries`` takes a :class:`QueryEnvelope` and
answers a :class:`QueryResponse`. Errors are problem documents
(:mod:`tgzr.orgs.contract.problems`).

Requests forbid unknown fields, so a typo is a ``422 validation`` and not a
silently ignored option. Responses ignore unknown fields, so an older client
keeps working against a newer org.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = [
    "COMMAND_NAME_PATTERN",
    "IDEMPOTENCY_KEY_HEADER",
    "IDEMPOTENT_REPLAYED_HEADER",
    "LAST_EVENT_ID",
    "LAST_EVENT_ID_HEADER",
    "QUERY_NAME_PATTERN",
    "TRACEPARENT_HEADER",
    "CommandEnvelope",
    "CommandResult",
    "QueryEnvelope",
    "QueryResponse",
    "check_command_name",
    "check_query_name",
]

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
"""Request header: the client's idempotency key for a command (V3-D7)."""
IDEMPOTENT_REPLAYED_HEADER = "Idempotent-Replayed"
"""Response header: ``true`` when the response is a replay of a stored result."""
LAST_EVENT_ID = "Last-Event-ID"
"""Request header: the position to resume an SSE subscription after (V3-D11)."""
LAST_EVENT_ID_HEADER = LAST_EVENT_ID
TRACEPARENT_HEADER = "traceparent"
"""W3C trace context header, optional on every request."""

_SEGMENT = r"[A-Za-z_][A-Za-z0-9_]*"
COMMAND_NAME_PATTERN = rf"^{_SEGMENT}(?:\.{_SEGMENT}){{2,}}$"
"""``<ns>.<Aggregate>.<command>``: the stream type is everything before the last dot."""
QUERY_NAME_PATTERN = rf"^{_SEGMENT}(?:\.{_SEGMENT})+$"
"""``<ns>.<name>``: the namespace is everything before the last dot."""

_COMMAND_NAME = re.compile(COMMAND_NAME_PATTERN)
_QUERY_NAME = re.compile(QUERY_NAME_PATTERN)


def check_command_name(name: str) -> str:
    """Return ``name`` if it is a valid command name, or raise ``ValueError``."""
    if not _COMMAND_NAME.match(name):
        raise ValueError(
            f"invalid command name {name!r}: write it '<ns>.<Aggregate>.<command>', "
            "for example 'tickets.Ticket.open' (letters, digits and underscores between the dots)"
        )
    return name


def check_query_name(name: str) -> str:
    """Return ``name`` if it is a valid query name, or raise ``ValueError``."""
    if not _QUERY_NAME.match(name):
        raise ValueError(
            f"invalid query name {name!r}: write it '<ns>.<name>', "
            "for example 'tickets.open_tickets' (letters, digits and underscores between the dots)"
        )
    return name


class CommandEnvelope(BaseModel):
    """The body of ``POST /commands``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    command: str = Field(pattern=COMMAND_NAME_PATTERN, description="<stream type>.<command name>")
    aggregate_id: str | None = Field(default=None, description="Omitted for a creating command")
    expected_version: int | None = Field(default=None, ge=0, description="Refuse the command if the aggregate moved on")
    payload: dict[str, Any] = Field(default_factory=dict[str, Any])

    @property
    def stream_type(self) -> str:
        return self.command.rpartition(".")[0]

    @property
    def command_name(self) -> str:
        return self.command.rpartition(".")[2]


class CommandResult(BaseModel):
    """The response of ``POST /commands``."""

    model_config = ConfigDict(frozen=True)

    command_id: str
    aggregate_id: str
    position: int
    events: list[str] = Field(default_factory=list[str], description="The ids of the appended events")
    replayed: bool = False


class QueryEnvelope(BaseModel):
    """The body of ``POST /queries``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(pattern=QUERY_NAME_PATTERN, description="<ns>.<name>")
    params: dict[str, Any] = Field(default_factory=dict[str, Any])
    min_position: int | None = Field(
        default=None, ge=0, description="Wait (up to 2 s) for the query's projections to reach it"
    )

    @property
    def namespace(self) -> str:
        return self.query.rpartition(".")[0]


class QueryResponse(BaseModel):
    """The response of ``POST /queries``: the projection position and the result."""

    model_config = ConfigDict(frozen=True)

    position: int
    result: Any = None
