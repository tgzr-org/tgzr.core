"""Which events a principal may read (``GET /events``, ``GET /events/stream``).

M2 rule (module API 1/2 permissions, before the access closure of M3):

- ``org:events:read`` reads everything;
- otherwise an event is readable when the principal holds the read permission
  of its aggregate type (``module.aggregate(..., read_permission=...)``);
- an event whose access object is ``user:<member id>`` (user documents) is
  readable by that member only, whatever the permissions say. This closes the
  owner-filtering gap of D62.

The stream type filter runs in SQL; the per-owner check runs on the page.
M3 replaces both with a join on the access closure (V3-D17).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from tgzr.orgs.eventstore import EventFilter, StoredEvent
from tgzr.orgs.org.auth import PERM_EVENTS_READ, Principal

USER_OBJECT_PREFIX = "user:"


@dataclass(frozen=True)
class ReadScope:
    """What a principal may read, as an SQL filter plus a per-event check."""

    filter: EventFilter
    user_object: str | None  # "user:<member id>" for a member
    everything: bool

    def allows(self, ev: StoredEvent) -> bool:
        if ev.access_object.startswith(USER_OBJECT_PREFIX):
            return ev.access_object == self.user_object
        return True  # the SQL filter already restricted the stream types


def read_scope(org, principal: Principal, requested: EventFilter) -> ReadScope | None:
    """The filter to read with, or None when nothing requested is readable."""
    user_object = None
    if principal.kind == "user":
        member = org.member_book.by_identity(principal.issuer, principal.subject)
        if member is not None:
            user_object = f"{USER_OBJECT_PREFIX}{member.id}"
    if principal.allows(PERM_EVENTS_READ):
        return ReadScope(requested, user_object, True)
    readable = {
        t
        for t, spec in org.registry.aggregates.items()
        if principal.allows(spec.read_permission) or _owner_readable(spec.cls)
    }
    types = readable & requested.stream_types if requested.stream_types else readable
    if requested.event_types:
        # Keep only event types of readable aggregates (an event type names its aggregate).
        allowed_events = frozenset(e for e in requested.event_types if e.rsplit(".", 1)[0] in readable)
        if not allowed_events:
            return None
        flt = EventFilter(
            allowed_events, frozenset(types), requested.stream_ids, requested.access_objects, requested.correlation_id
        )
        return ReadScope(flt, user_object, False)
    if not types:
        return None
    flt = EventFilter(
        requested.event_types,
        frozenset(types),
        requested.stream_ids,
        requested.access_objects,
        requested.correlation_id,
    )
    return ReadScope(flt, user_object, False)


def _owner_readable(cls: type) -> bool:
    """Aggregates whose events carry a ``user:`` access object are readable by
    their owner: the per-event check decides."""
    return bool(getattr(cls, "OWNER_READABLE", False))


def split_csv(values: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    for v in values or ():
        out.extend(x for x in v.split(",") if x)
    return out
