"""Aggregates without a library (event-store.md, "Aggregates").

The module-facing syntax of the ``tgzr-org-module`` skill is kept::

    class Person(OrgAggregate):
        TOPIC = "directory.Person"

        class Registered(OrgAggregate.Created):
            TOPIC = "directory.Person.Registered"
            PERSONAL_FIELDS = ("name",)
            name: str

        class Renamed(OrgAggregate.Event):
            TOPIC = "directory.Person.Renamed"
            name: str

        @event(Registered)
        def __init__(self, name: str) -> None:
            self.name = name

        @event(Renamed)
        def rename(self, name: str) -> None:
            self.name = name

- Events are frozen pydantic models (:class:`~tgzr.orgs.contract.DomainEvent`)
  declared inside the aggregate. Their ``TOPIC`` must start with the
  aggregate's ``TOPIC``.
- ``@event(EventCls)`` makes a method both the trigger (a command handler calls
  it: the arguments are validated into a new event, applied and kept pending)
  and the mutator (applied on replay with the stored event's fields). On
  ``__init__``, the event must be a ``Created`` subclass: ``Person(name=...)``
  creates a new aggregate.
- The aggregate id is a UUID string, or what an optional
  ``create_id(**fields)`` staticmethod returns (deterministic ids).
- Who acted is no longer stamped on the event: :class:`AppendContext` carries
  it (the command bus fills it). Aggregates can be built anywhere.
"""

from __future__ import annotations

import functools
import inspect
import uuid
from collections.abc import Callable, Iterable
from typing import Any, ClassVar, Self, TypeVar, cast

from tgzr.orgs.contract import DomainEvent

from .types import ORG_SELF

__all__ = [
    "OrgAggregate",
    "aggregate_class",
    "aggregate_type_of_event",
    "event",
    "event_class",
    "event_types",
    "registered_event_classes",
]

# event topic -> aggregate topic; aggregate topic -> class; event topic -> class.
_EVENT_TO_AGGREGATE: dict[str, str] = {}
_AGGREGATES: dict[str, type[OrgAggregate]] = {}
_EVENT_CLASSES: dict[str, type[DomainEvent]] = {}

_F = TypeVar("_F", bound=Callable[..., Any])

_EVENT_ATTR = "__tgzr_event__"
_APPLY_ATTR = "__tgzr_apply__"


def aggregate_type_of_event(event_topic: str) -> str:
    """The aggregate type of an event type, also for modules that are not loaded
    (their events stay in the log forever): then derived from the topic."""
    try:
        return _EVENT_TO_AGGREGATE[event_topic]
    except KeyError:
        return event_topic.rsplit(".", 1)[0]


def aggregate_class(aggregate_type: str) -> type[OrgAggregate] | None:
    return _AGGREGATES.get(aggregate_type)


def event_class(event_type: str) -> type[DomainEvent] | None:
    """The loaded event class of a stored event type, or None."""
    return _EVENT_CLASSES.get(event_type)


def registered_event_classes() -> dict[str, type[DomainEvent]]:
    return dict(_EVENT_CLASSES)


def _nested_events(cls: type) -> Iterable[type[DomainEvent]]:
    """The aggregate's event classes: declared inside it, or defined in the
    module's contract and assigned on it (``Created = contract.TaskCreated``)."""
    for value in vars(cls).values():
        if isinstance(value, type) and issubclass(value, DomainEvent) and value.TOPIC:
            yield value


def event_types(cls: type[OrgAggregate]) -> list[str]:
    """Event types (``TOPIC``) an aggregate class can emit, sorted."""
    return sorted(e.TOPIC for e in _nested_events(cls) if not getattr(e, "PLACEHOLDER", False))


def event(event_cls: type[DomainEvent]) -> Callable[[_F], _F]:
    """Decorate an aggregate method: trigger on call, mutator on replay."""
    if not (isinstance(event_cls, type) and issubclass(event_cls, DomainEvent)):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise TypeError(f"@event needs an event class, got {event_cls!r}")

    def decorate(fn: _F) -> _F:
        sig = inspect.signature(fn)
        params = [p for p in list(sig.parameters)[1:]]
        unknown = [p for p in params if p not in event_cls.model_fields]
        if unknown:
            raise TypeError(
                f"{fn.__qualname__}: parameters {unknown} are not fields of {event_cls.__qualname__}; "
                "every argument of an @event method is stored in the event"
            )

        def values_of(self: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
            bound = sig.bind(self, *args, **kwargs)
            bound.apply_defaults()
            values = dict(bound.arguments)
            values.pop(next(iter(sig.parameters)))
            return values

        if fn.__name__ == "__init__":
            # Any event may create an aggregate (contract events are plain DomainEvents).

            @functools.wraps(fn)
            def init(self: OrgAggregate, *args: Any, **kwargs: Any) -> None:
                explicit_id = kwargs.pop("id", None)
                values = values_of(self, args, kwargs)
                ev = event_cls(**values)
                new_id = explicit_id if explicit_id is not None else type(self)._new_id(values)  # pyright: ignore[reportPrivateUsage]
                self._start(new_id)  # pyright: ignore[reportPrivateUsage]
                self._trigger(ev)  # pyright: ignore[reportPrivateUsage]

            setattr(init, _EVENT_ATTR, event_cls)
            setattr(init, _APPLY_ATTR, fn)
            return cast(_F, init)

        @functools.wraps(fn)
        def method(self: OrgAggregate, *args: Any, **kwargs: Any) -> None:
            if getattr(self, "_tgzr_id", None) is None:
                raise RuntimeError(f"{fn.__qualname__} called on an aggregate that was never created")
            self._trigger(event_cls(**values_of(self, args, kwargs)))  # pyright: ignore[reportPrivateUsage]

        setattr(method, _EVENT_ATTR, event_cls)
        setattr(method, _APPLY_ATTR, fn)
        return cast(_F, method)

    return decorate


class OrgAggregate:
    """Base class of every aggregate. Subclass it and set ``TOPIC``."""

    TOPIC: ClassVar[str]
    # event class -> the undecorated method applying it (built per subclass)
    _mutators: ClassVar[dict[type[DomainEvent], Callable[..., Any]]] = {}

    class Event(DomainEvent):
        """Base class of an aggregate's events."""

        PLACEHOLDER: ClassVar[bool] = False  # V2 compatibility; never emitted

    class Created(Event):
        """Base class of the event that creates an aggregate."""

    _tgzr_id: str | None
    _tgzr_version: int
    _tgzr_pending: list[DomainEvent]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        topic = cls.__dict__.get("TOPIC")
        if not topic:
            raise TypeError(f"{cls.__qualname__} must declare an explicit TOPIC ('<module>.<Aggregate>')")
        mutators: dict[type[DomainEvent], Callable[..., Any]] = {}
        for base in reversed(cls.__mro__[1:]):
            mutators.update(getattr(base, "_mutators", {}))
        for value in vars(cls).values():
            ev_cls = getattr(value, _EVENT_ATTR, None)
            if ev_cls is not None:
                mutators[ev_cls] = getattr(value, _APPLY_ATTR)
        cls._mutators = mutators
        events = list(_nested_events(cls))
        for ev_cls in events:  # validate before registering anything
            if not ev_cls.TOPIC.startswith(topic + "."):
                raise TypeError(f"event TOPIC {ev_cls.TOPIC!r} must start with {topic!r}.")
        _AGGREGATES[topic] = cls
        for ev_cls in events:
            _EVENT_TO_AGGREGATE[ev_cls.TOPIC] = topic
            _EVENT_CLASSES[ev_cls.TOPIC] = ev_cls

    # -- identity and state ------------------------------------------------

    @property
    def id(self) -> str:
        if self._tgzr_id is None:
            raise RuntimeError("aggregate not created")
        return self._tgzr_id

    @property
    def version(self) -> int:
        """Number of events applied, including pending ones."""
        return self._tgzr_version

    @property
    def pending_events(self) -> list[DomainEvent]:
        return list(self._tgzr_pending)

    @property
    def _pending_events(self) -> list[DomainEvent]:  # V2 name used by the command bus
        return self._tgzr_pending

    def access_object(self) -> str:
        """The object read access to this aggregate's events is checked on.
        ``org:self`` by default; entity extensions return ``entity:<id>`` (M3)."""
        return ORG_SELF

    @classmethod
    def _new_id(cls, values: dict[str, Any]) -> str:
        factory = getattr(cls, "create_id", None)
        if factory is None:
            return str(uuid.uuid4())
        wanted = inspect.signature(factory).parameters
        return str(factory(**{k: v for k, v in values.items() if k in wanted}))

    def _start(self, aggregate_id: Any) -> None:
        self._tgzr_id = str(aggregate_id)
        self._tgzr_version = 0
        self._tgzr_pending = []

    def _trigger(self, ev: DomainEvent) -> None:
        self._apply(ev)
        self._tgzr_pending.append(ev)

    def _apply(self, ev: DomainEvent) -> None:
        mutator = type(self)._mutators.get(type(ev))
        if mutator is None:
            raise TypeError(f"{type(self).__qualname__} has no @event method for {type(ev).TOPIC}")
        params = list(inspect.signature(mutator).parameters)[1:]
        mutator(self, **{p: getattr(ev, p) for p in params})
        self._tgzr_version += 1

    def _mark_saved(self) -> None:
        """Called by the store once the pending events are appended."""
        self._tgzr_pending = []

    @classmethod
    def blank(cls, aggregate_id: str) -> Self:
        """An aggregate with no events yet (version 0), for entity extensions: the
        first event of the stream is whatever the first command emits. Its
        attributes come from class-level defaults."""
        obj = cls.__new__(cls)
        obj._start(aggregate_id)
        return obj

    # -- replay -------------------------------------------------------------

    @classmethod
    def _replay(cls, aggregate_id: str, events: Iterable[tuple[type[DomainEvent], dict[str, Any]]]) -> Self:
        """Rebuild from stored events (already upcast and decrypted). Values are
        not validated: an erased personal field reads as ``None``."""
        obj = cls.__new__(cls)
        obj._start(aggregate_id)
        for ev_cls, data in events:
            known = {k: v for k, v in data.items() if k in ev_cls.model_fields}
            obj._apply(ev_cls.model_construct(**known))
        if obj._tgzr_version == 0:
            raise ValueError(f"{cls.TOPIC} {aggregate_id}: no events")
        return obj

    def __repr__(self) -> str:
        return f"<{type(self).__qualname__} {self._tgzr_id} v{self._tgzr_version}>"
