"""Events as public API (V3-D8): the event base class and the stored event.

A module's event classes subclass :class:`DomainEvent`. They are pydantic
models, frozen, with class-level metadata:

- ``TOPIC``: the stored event type, ``"<ns>.<Aggregate>.<Event>"``. Renaming a
  Python class never breaks the log, because the topic is what is stored.
- ``class_version``: the schema version. An incompatible change bumps it and
  adds ``upcast_v<N>_v<N+1>(data: dict) -> dict`` as a ``staticmethod``.
- ``PERSONAL_FIELDS``: fields encrypted with the data subject's key (D28).
- ``DATA_SUBJECT``: the field holding the data subject's id; ``None`` (the
  default) means the stream (aggregate) id itself.

:class:`StoredEvent` is what readers get back from the log: projections,
reactions, subscriptions and remote clients.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, ClassVar, TypeVar

from pydantic import BaseModel, ConfigDict, PrivateAttr, computed_field

__all__ = ["DomainEvent", "StoredEvent", "typed", "upcast", "upcasters_of"]

# The stream id is the data subject (V2 spelled it "originator_id").
_STREAM_SUBJECT = (None, "originator_id", "stream_id")


class DomainEvent(BaseModel):
    """Base class of every event type. Subclass it and set ``TOPIC``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    TOPIC: ClassVar[str] = ""
    class_version: ClassVar[int] = 1
    PERSONAL_FIELDS: ClassVar[tuple[str, ...]] = ()
    DATA_SUBJECT: ClassVar[str | None] = None

    _stored: StoredEvent | None = PrivateAttr(default=None)

    @property
    def stored(self) -> StoredEvent:
        """The stored event this one was read from (:func:`typed`): ``position``,
        ``stream_id``, ``actor``, ``occurred_at``... Raises for an event built by hand."""
        if self._stored is None:
            raise AttributeError(f"{type(self).__name__} was not read from the log (see tgzr.orgs.contract.typed)")
        return self._stored

    @classmethod
    def subject_of(cls, data: dict[str, Any], stream_id: str) -> str:
        """The data subject's id for an event of this class with ``data``."""
        if cls.DATA_SUBJECT in _STREAM_SUBJECT:
            return stream_id
        value = data.get(cls.DATA_SUBJECT)  # type: ignore[arg-type]
        if value is None:
            raise ValueError(f"{cls.TOPIC}: DATA_SUBJECT field {cls.DATA_SUBJECT!r} is empty")
        return str(value)


def upcasters_of(cls: type[DomainEvent]) -> list[Callable[[dict[str, Any]], Any]]:
    """The upcasters from version 1 to ``class_version``, in order.

    A missing step is an error: an event stored at version N could not be read.
    """
    steps: list[Callable[[dict[str, Any]], Any]] = []
    for n in range(1, cls.class_version):
        fn = getattr(cls, f"upcast_v{n}_v{n + 1}", None)
        if fn is None:
            raise TypeError(f"{cls.TOPIC}: class_version {cls.class_version} needs upcast_v{n}_v{n + 1}")
        steps.append(fn)
    return steps


def upcast(cls: type[DomainEvent], data: dict[str, Any], stored_version: int) -> dict[str, Any]:
    """Bring ``data`` stored at ``stored_version`` to ``cls.class_version``.

    Upcasters receive a copy and return the new dict. For compatibility with V2
    upcasters, one that mutates its argument and returns ``None`` also works.
    Personal fields are still encrypted markers here: upcasters may move or
    default them but never read their values.
    """
    if stored_version > cls.class_version:
        raise ValueError(
            f"{cls.TOPIC}: stored schema version {stored_version} is newer than the code's "
            f"{cls.class_version}; upgrade the module that owns it"
        )
    current = dict(data)
    for n in range(stored_version, cls.class_version):
        fn = getattr(cls, f"upcast_v{n}_v{n + 1}", None)
        if fn is None:
            raise TypeError(f"{cls.TOPIC}: missing upcast_v{n}_v{n + 1}")
        result = fn(current)
        if result is not None:
            current = dict(result)
    return current


class StoredEvent(BaseModel):
    """One event read back from the log (event-store.md, "Reading")."""

    model_config = ConfigDict(frozen=True)

    position: int
    event_id: str
    stream_type: str
    stream_id: str
    stream_version: int
    event_type: str
    schema_version: int
    occurred_at: datetime
    actor: str
    app: str = ""
    module: str
    command_id: str | None = None
    correlation_id: str | None = None
    causation_id: str | None = None
    access_object: str = "org:self"
    traceparent: str | None = None
    data: dict[str, Any]

    # Aliases kept for module API 1/2 code (event-store.md). Computed fields, so
    # JSON for V2 clients (``/events``, the WebSocket stream) keeps them too.
    @computed_field  # type: ignore[prop-decorator]
    @property
    def aggregate_type(self) -> str:
        return self.stream_type

    @computed_field  # type: ignore[prop-decorator]
    @property
    def aggregate_id(self) -> str:
        return self.stream_id

    @computed_field  # type: ignore[prop-decorator]
    @property
    def aggregate_version(self) -> int:
        return self.stream_version

    @computed_field  # type: ignore[prop-decorator]
    @property
    def timestamp(self) -> datetime:
        return self.occurred_at


E = TypeVar("E", bound=DomainEvent)


def typed(stored: StoredEvent, cls: type[E]) -> E:
    """A stored event read into its class (V3-D66): ``data`` upcast from the version it was
    stored at, then validated. The stored metadata stay reachable as ``event.stored``::

        ev = typed(stored, contract.MembersAdded)
        ev.collection_id, ev.stored.position

    Raises ``ValueError`` when the stored type is not ``cls.TOPIC``."""
    if stored.event_type != cls.TOPIC:
        raise ValueError(f"a {stored.event_type} event is not a {cls.TOPIC} ({cls.__name__})")
    out = cls.model_validate(upcast(cls, stored.data, stored.schema_version))
    out._stored = stored
    return out
