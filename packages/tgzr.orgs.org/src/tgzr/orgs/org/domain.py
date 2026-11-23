"""Aggregate base class for org modules (module API 1 syntax, V3 implementation).

Aggregates now come from :mod:`tgzr.orgs.eventstore` (no library, V3-D4).
Aggregates and events declare explicit, namespaced ``TOPIC`` strings
(``"<module>.<Aggregate>"`` and ``"<module>.<Aggregate>.<Event>"``): these are
the stored event types, so renaming or moving Python classes never breaks the
log. Personal fields are listed in ``PERSONAL_FIELDS``; ``DATA_SUBJECT`` names
the field holding the data subject's id (default: the aggregate itself).

Who acted (actor, app, module) is no longer stamped on the event by a context
variable: the command bus passes an :class:`~tgzr.orgs.eventstore.AppendContext`
to the store, which records it in the event's columns.
"""

from __future__ import annotations

from tgzr.orgs.eventstore import (
    OrgAggregate,
    aggregate_class,
    aggregate_type_of_event,
    event,
    event_class,
    event_types,
)

__all__ = [
    "OrgAggregate",
    "aggregate_class",
    "aggregate_type_of_event",
    "event",
    "event_class",
    "event_types",
]
