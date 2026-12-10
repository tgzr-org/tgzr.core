"""The light contract of tgzr orgs (V3-D10).

Importable without the org server or a database: module contracts, NiceApps,
reactors and DCC plugins depend on it. It imports only pydantic and the
standard library.

- events: ``DomainEvent`` (alias ``EventModel``), ``StoredEvent``, ``typed`` (V3-D66), ``upcast``;
- envelopes: ``CommandEnvelope``, ``CommandResult``, ``QueryEnvelope``, ``QueryResponse``, header names;
- problems: ``Problem``, ``ProblemCode``, ``ProblemError`` (RFC 9457);
- refs: ``CommandRef``, ``QueryRef``, ``NoPayload``, ``NoParams``;
- cloudevents: ``to_cloudevent``, ``from_cloudevent``, ``is_own_event``;
- secrets (V3-D62): ``SecretRef`` (a model field naming a secret), ``secret_refs``.
"""

from ._version import __version__ as __version__
from .builtins.secrets import SecretRef, secret_refs
from .cloudevents import (
    CLOUDEVENTS_MEDIA_TYPE,
    CLOUDEVENTS_SPECVERSION,
    from_cloudevent,
    is_own_event,
    to_cloudevent,
)
from .envelopes import (
    COMMAND_NAME_PATTERN,
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    LAST_EVENT_ID,
    LAST_EVENT_ID_HEADER,
    QUERY_NAME_PATTERN,
    TRACEPARENT_HEADER,
    CommandEnvelope,
    CommandResult,
    QueryEnvelope,
    QueryResponse,
    check_command_name,
    check_query_name,
)
from .events import DomainEvent, StoredEvent, typed, upcast, upcasters_of
from .problems import PROBLEM_BASE, PROBLEM_MEDIA_TYPE, Problem, ProblemCode, ProblemError
from .refs import CommandRef, NoParams, NoPayload, QueryRef, SettingsKeyRef

EventModel = DomainEvent
"""The name api.md's contract examples use for :class:`DomainEvent`."""

__all__ = [
    "CLOUDEVENTS_MEDIA_TYPE",
    "CLOUDEVENTS_SPECVERSION",
    "COMMAND_NAME_PATTERN",
    "IDEMPOTENCY_KEY_HEADER",
    "IDEMPOTENT_REPLAYED_HEADER",
    "LAST_EVENT_ID",
    "LAST_EVENT_ID_HEADER",
    "PROBLEM_BASE",
    "PROBLEM_MEDIA_TYPE",
    "QUERY_NAME_PATTERN",
    "TRACEPARENT_HEADER",
    "CommandEnvelope",
    "CommandRef",
    "CommandResult",
    "DomainEvent",
    "EventModel",
    "NoParams",
    "NoPayload",
    "Problem",
    "ProblemCode",
    "ProblemError",
    "QueryEnvelope",
    "QueryRef",
    "QueryResponse",
    "SecretRef",
    "SettingsKeyRef",
    "StoredEvent",
    "__version__",
    "check_command_name",
    "check_query_name",
    "from_cloudevent",
    "is_own_event",
    "secret_refs",
    "to_cloudevent",
    "typed",
    "upcast",
    "upcasters_of",
]
