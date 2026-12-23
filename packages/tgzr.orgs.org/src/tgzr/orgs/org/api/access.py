"""Which events a principal may read (``GET /events``, ``GET /events/stream``).

Rules (V3-D84, decided by ``Org.decide``):

- ``org:events:read`` on ``org:self`` reads everything (org admins);
- an aggregate type whose read permission is bound only on ``org`` and granted
  to the principal on ``org:self`` is readable whole (a system principal: its
  fixed permissions);
- otherwise, when relations grant that read permission (the module's bindings),
  each event is readable if the principal may use the permission on the event's
  access object (``entity:<id>``: the access closure, V3-D17), one indexed probe
  per distinct object, remembered for the scope's life;
- an event whose access object is ``user:<member id>`` (user documents) is
  readable by that member only, whatever the permissions say (D62).

The stream type filter runs in SQL; the per-object checks run on the page.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from tgzr.orgs.eventstore import EventFilter, StoredEvent
from tgzr.orgs.org.auth import PERM_EVENTS_READ, Principal

USER_OBJECT_PREFIX = "user:"


@dataclass(frozen=True)
class ReadScope:
    """What a principal may read, as an SQL filter plus a per-event check."""

    filter: EventFilter
    user_object: str | None  # "user:<member id>" for a member
    everything: bool
    # Stream types readable through relations: stream type -> its read permission.
    relational: dict[str, str] = field(default_factory=dict)
    org: Any = None
    principal: Principal | None = None
    _seen: dict[tuple[str, str], bool] = field(default_factory=dict, compare=False)

    def allows(self, ev: StoredEvent) -> bool:
        if ev.access_object.startswith(USER_OBJECT_PREFIX):
            return ev.access_object == self.user_object
        perm = self.relational.get(ev.stream_type)
        if perm is None:
            return True  # the SQL filter already restricted the stream types
        key = (perm, ev.access_object)
        hit = self._seen.get(key)
        if hit is None:
            if len(self._seen) > 10_000:  # a long-lived stream: forget, the index may have moved
                self._seen.clear()
            hit = self._seen[key] = bool(self.org.decide(self.principal, perm, ev.access_object))
        return hit


def read_scope(org, principal: Principal, requested: EventFilter) -> ReadScope | None:
    """The filter to read with, or None when nothing requested is readable."""
    user_object = None
    if principal.kind == "user":
        member = org.member_book.by_identity(principal.issuer, principal.subject)
        if member is not None:
            user_object = f"{USER_OBJECT_PREFIX}{member.id}"
    system = principal.kind == "system"
    bindings = None
    if not system:
        with org.read_engine.connect() as conn:
            bindings = org.bindings(conn)

    def granted(permission: str) -> bool:
        return principal.allows(permission) if system else org.allows(principal, permission)

    def whole(permission: str) -> bool:
        if system:
            return principal.allows(permission)
        # Bound on org only (directory:read...): granted on org:self, readable whole. A permission
        # also bound on entities is read per object below, never whole.
        return set(bindings.effective(permission)) <= {"org"} and org.allows(principal, permission)

    if granted(PERM_EVENTS_READ):
        return ReadScope(requested, user_object, True)
    readable = {
        t for t, spec in org.registry.aggregates.items() if whole(spec.read_permission) or _owner_readable(spec.cls)
    }
    relational: dict[str, str] = {}
    if bindings is not None:
        for t, spec in org.registry.aggregates.items():
            if t not in readable and bindings.effective(spec.read_permission):
                relational[t] = spec.read_permission
        readable |= set(relational)
    types = readable & requested.stream_types if requested.stream_types else readable
    if requested.event_types:
        # Keep only event types of readable aggregates (an event type names its aggregate).
        allowed_events = frozenset(e for e in requested.event_types if e.rsplit(".", 1)[0] in readable)
        if not allowed_events:
            return None
        flt = EventFilter(
            allowed_events, frozenset(types), requested.stream_ids, requested.access_objects, requested.correlation_id
        )
        return ReadScope(flt, user_object, False, relational, org, principal)
    if not types:
        return None
    flt = EventFilter(
        requested.event_types,
        frozenset(types),
        requested.stream_ids,
        requested.access_objects,
        requested.correlation_id,
    )
    return ReadScope(flt, user_object, False, relational, org, principal)


def _owner_readable(cls: type) -> bool:
    """Aggregates whose events carry a ``user:`` access object are readable by
    their owner: the per-event check decides."""
    return bool(getattr(cls, "OWNER_READABLE", False))


def split_csv(values: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    for v in values or ():
        out.extend(x for x in v.split(",") if x)
    return out
