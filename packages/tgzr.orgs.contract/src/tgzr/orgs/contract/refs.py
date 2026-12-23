"""Typed handles on a module's commands and queries (V3-D10).

A module's ``contract.py`` declares them next to its pydantic models::

    open_ticket = CommandRef[OpenTicket]("tickets.Ticket.open", creates=True)
    close_ticket = CommandRef[NoPayload]("tickets.Ticket.close")
    open_tickets = QueryRef[TicketFilter, list[TicketRow]]("tickets.open_tickets")

The server binds its handlers to the same refs, and clients call through them,
so the names and models cannot drift apart.

How the models are found: ``CommandRef[OpenTicket]`` returns a cached subclass
of ``CommandRef`` that stores ``OpenTicket``. The model is a property of the
class, so it does not depend on ``__orig_class__`` (which Python sets only
after ``__init__`` and not at all for classes with ``__slots__``). Type
checkers see an ordinary ``Generic`` class.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, ClassVar, Generic, TypeVar, cast, get_args, get_origin

from pydantic import BaseModel, ConfigDict, TypeAdapter

from .envelopes import CommandEnvelope, QueryEnvelope, check_command_name, check_query_name

__all__ = ["CommandRef", "NoParams", "NoPayload", "OrgRelationRef", "QueryRef", "SettingsKeyRef"]

PayloadT = TypeVar("PayloadT", bound=BaseModel)
ParamsT = TypeVar("ParamsT", bound=BaseModel)
ResultT = TypeVar("ResultT")
SettingsT = TypeVar("SettingsT", bound=BaseModel)


class NoPayload(BaseModel):
    """The payload of a command that takes none."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class NoParams(BaseModel):
    """The params of a query that takes none."""

    model_config = ConfigDict(frozen=True, extra="forbid")


_SPECIALIZED: dict[tuple[type, Any], type] = {}


def _type_name(tp: Any) -> str:
    origin, args = get_origin(tp), get_args(tp)
    if origin is not None and args:
        return f"{_type_name(origin)}[{', '.join(_type_name(a) for a in args)}]"
    if isinstance(tp, type):
        return tp.__qualname__
    return repr(tp).replace("typing.", "")


def _model_class(owner: str, what: str, tp: Any) -> type[BaseModel]:
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return tp
    raise TypeError(f"{owner}[...]: the {what} must be a pydantic BaseModel subclass, got {tp!r}")


def _specialize(cls: type, key: Any, attrs: dict[str, Any], label: str) -> type:
    """The subclass of ``cls`` that stores ``attrs`` (cached per ``key``)."""
    try:
        cached = _SPECIALIZED.get((cls, key))
    except TypeError:  # an unhashable type argument: build a new subclass each time
        cached, key = None, None
    if cached is not None:
        return cached
    name = f"{cls.__name__}[{label}]"
    sub = type(name, (cls,), {"__slots__": (), "__module__": cls.__module__, "__qualname__": name, **attrs})
    if key is not None:
        _SPECIALIZED[(cls, key)] = sub
    return sub


def _is_unspecialized(item: Any) -> bool:
    """Whether ``item`` holds a ``TypeVar`` or ``Any``: an annotation, not a declaration."""
    items: tuple[Any, ...] = cast(tuple[Any, ...], item) if isinstance(item, tuple) else (item,)
    return any(isinstance(i, TypeVar) or i is Any for i in items)


class CommandRef(Generic[PayloadT]):
    """A typed handle on one command: ``CommandRef[PayloadModel]("<ns>.<Aggregate>.<command>")``.

    ``creates=True`` marks a command that creates its aggregate: it is sent
    without an ``aggregate_id`` (the org returns the new one).
    """

    __slots__ = ("_creates", "_name")
    _payload_type: ClassVar[type[BaseModel] | None] = None

    def __class_getitem__(cls, item: Any) -> Any:
        if _is_unspecialized(item):
            # CommandRef[PayloadT] or CommandRef[Any] in an annotation evaluated at runtime.
            return cls
        if cls._payload_type is not None:
            raise TypeError(f"{cls.__name__} already has its payload model")
        model = _model_class("CommandRef", "payload model", item)
        return _specialize(cls, model, {"_payload_type": model}, _type_name(model))

    def __init__(self, name: str, *, creates: bool = False) -> None:
        if type(self)._payload_type is None:
            raise TypeError(
                f"CommandRef({name!r}) has no payload model: write CommandRef[MyPayload]({name!r}), "
                "or CommandRef[NoPayload](...) for a command without a payload"
            )
        self._name = check_command_name(name)
        self._creates = bool(creates)

    @property
    def name(self) -> str:
        """``<ns>.<Aggregate>.<command>``."""
        return self._name

    @property
    def creates(self) -> bool:
        return self._creates

    @property
    def stream_type(self) -> str:
        """``<ns>.<Aggregate>``: everything before the last dot."""
        return self._name.rpartition(".")[0]

    @property
    def command_name(self) -> str:
        return self._name.rpartition(".")[2]

    @property
    def namespace(self) -> str:
        """``<ns>``: the stream type without its aggregate."""
        return self.stream_type.rpartition(".")[0]

    @property
    def payload_model(self) -> type[PayloadT]:
        return cast(type[PayloadT], type(self)._payload_type)

    def validate_payload(self, payload: PayloadT | Mapping[str, Any]) -> PayloadT:
        """``payload`` validated by the payload model (raises pydantic's ``ValidationError``)."""
        return self.payload_model.model_validate(payload)

    def envelope(
        self,
        payload: PayloadT | Mapping[str, Any],
        aggregate_id: str | None = None,
        expected_version: int | None = None,
    ) -> CommandEnvelope:
        """The ``POST /commands`` body for this command.

        The payload is validated by the payload model, then dumped in JSON mode.
        A command that does not create its aggregate needs ``aggregate_id``.
        """
        if aggregate_id is None and not self._creates:
            raise ValueError(
                f"{self._name} acts on an existing {self.stream_type}: pass aggregate_id= "
                "(only a command declared with creates=True is sent without one)"
            )
        validated = self.validate_payload(payload)
        return CommandEnvelope(
            command=self._name,
            aggregate_id=aggregate_id,
            expected_version=expected_version,
            payload=validated.model_dump(mode="json"),
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CommandRef):
            return NotImplemented
        o = cast("CommandRef[Any]", other)
        return (self._name, self._creates, type(self)._payload_type) == (
            o._name,
            o._creates,
            type(o)._payload_type,
        )

    def __hash__(self) -> int:
        return hash(("CommandRef", self._name))

    def __repr__(self) -> str:
        creates = ", creates=True" if self._creates else ""
        return f"CommandRef[{_type_name(type(self)._payload_type)}]({self._name!r}{creates})"


class QueryRef(Generic[ParamsT, ResultT]):
    """A typed handle on one query: ``QueryRef[ParamsModel, ResultType]("<ns>.<name>")``.

    The result type may be any type pydantic validates (``list[Row]``,
    ``dict[str, int]``...), not only a model.
    """

    __slots__ = ("_name",)
    _params_type: ClassVar[type[BaseModel] | None] = None
    _result_type: ClassVar[Any] = None
    _result_adapter: ClassVar[TypeAdapter[Any] | None] = None

    def __class_getitem__(cls, item: Any) -> Any:
        if _is_unspecialized(item):
            return cls
        if cls._params_type is not None:
            raise TypeError(f"{cls.__name__} already has its models")
        if not isinstance(item, tuple) or len(cast(tuple[Any, ...], item)) != 2:
            raise TypeError("QueryRef takes two type arguments: QueryRef[ParamsModel, ResultType]")
        params, result = cast(tuple[Any, Any], item)
        model = _model_class("QueryRef", "params model", params)
        label = f"{_type_name(model)}, {_type_name(result)}"
        return _specialize(
            cls,
            (model, result),
            {"_params_type": model, "_result_type": result, "_result_adapter": None},
            label,
        )

    def __init__(self, name: str) -> None:
        if type(self)._params_type is None:
            raise TypeError(
                f"QueryRef({name!r}) has no models: write QueryRef[MyParams, MyResult]({name!r}), "
                "or QueryRef[NoParams, MyResult](...) for a query without params"
            )
        self._name = check_query_name(name)

    @property
    def name(self) -> str:
        """``<ns>.<name>``."""
        return self._name

    @property
    def namespace(self) -> str:
        """``<ns>``: everything before the last dot."""
        return self._name.rpartition(".")[0]

    @property
    def query_name(self) -> str:
        return self._name.rpartition(".")[2]

    @property
    def params_model(self) -> type[ParamsT]:
        return cast(type[ParamsT], type(self)._params_type)

    @property
    def result_model(self) -> Any:
        """The result type, as written in ``QueryRef[..., ResultType]``."""
        return type(self)._result_type

    def _adapter(self) -> TypeAdapter[ResultT]:
        cls = type(self)
        if cls._result_adapter is None:
            cls._result_adapter = TypeAdapter(cls._result_type)
        return cast(TypeAdapter[ResultT], cls._result_adapter)

    def validate_params(self, params: ParamsT | Mapping[str, Any]) -> ParamsT:
        """``params`` validated by the params model (raises pydantic's ``ValidationError``)."""
        return self.params_model.model_validate(params)

    def envelope(self, params: ParamsT | Mapping[str, Any], min_position: int | None = None) -> QueryEnvelope:
        """The ``POST /queries`` body for this query (params validated, dumped in JSON mode)."""
        validated = self.validate_params(params)
        return QueryEnvelope(query=self._name, params=validated.model_dump(mode="json"), min_position=min_position)

    def parse_result(self, raw: Any) -> ResultT:
        """The ``result`` of a query response, validated by the result type."""
        return self._adapter().validate_python(raw)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, QueryRef):
            return NotImplemented
        o = cast("QueryRef[Any, Any]", other)
        mine = (self._name, type(self)._params_type, type(self)._result_type)
        return mine == (o._name, type(o)._params_type, type(o)._result_type)

    def __hash__(self) -> int:
        return hash(("QueryRef", self._name))

    def __repr__(self) -> str:
        cls = type(self)
        return f"QueryRef[{_type_name(cls._params_type)}, {_type_name(cls._result_type)}]({self._name!r})"


_SETTINGS_KEY = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")


class SettingsKeyRef(Generic[SettingsT]):
    """A typed handle on a settings key (V3-D49): ``SettingsKeyRef[Model]("<ns>.<name>")``.

    The model's fields must all have defaults: the effective value of any entity
    always validates. The module declares the key (``SettingsKey(ref, title=...)``)
    and clients read it (``session.settings(ref, entity_id)``)."""

    __slots__ = ("_name",)
    _model_type: ClassVar[type[BaseModel] | None] = None

    def __class_getitem__(cls, item: Any) -> Any:
        if _is_unspecialized(item):
            return cls
        if cls._model_type is not None:
            raise TypeError(f"{cls.__name__} already has its model")
        model = _model_class("SettingsKeyRef", "model", item)
        return _specialize(cls, model, {"_model_type": model}, _type_name(model))

    def __init__(self, name: str) -> None:
        if type(self)._model_type is None:
            raise TypeError(f"SettingsKeyRef({name!r}) has no model: write SettingsKeyRef[MyModel]({name!r})")
        if not _SETTINGS_KEY.match(name):
            raise ValueError(f"settings key {name!r}: expected '<module namespace>.<name>' (lowercase, digits, _)")
        self._name = name

    def __repr__(self) -> str:
        return f"SettingsKeyRef[{_type_name(self.model)}]({self._name!r})"

    @property
    def name(self) -> str:
        return self._name

    @property
    def namespace(self) -> str:
        return self._name.split(".", 1)[0]

    @property
    def model(self) -> type[SettingsT]:
        return cast(type[SettingsT], type(self)._model_type)

    def validate(self, values: Mapping[str, Any]) -> SettingsT:
        """Effective values (``settings.effective``'s ``values``) as the model."""
        return self.model.model_validate(dict(values))


_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class OrgRelationRef:
    """A relation a module declares on ``org`` (V3-D84, module API 3.0).

    ``OrgRelationRef("storage", "manager", title=..., description=...)`` names the
    relation ``storage:manager``: tuples are ``org:self#storage:manager@<subject>``.
    The module lists it in ``Module(org_relations=[...])`` and binds its permissions
    to :attr:`relation`; clients, reactors and docs name it through the ref, and admins
    read its title and description in the Org relations views."""

    __slots__ = ("_namespace", "_name", "title", "description")

    def __init__(self, namespace: str, name: str, *, title: str, description: str = "") -> None:
        if not _NAME.match(namespace) or not _NAME.match(name):
            raise ValueError(f"org relation {namespace}:{name}: write lowercase names like 'storage', 'manager'")
        if not title.strip():
            raise ValueError(f"org relation {namespace}:{name} needs a title (admins read it)")
        self._namespace = namespace
        self._name = name
        self.title = title
        self.description = description

    def __repr__(self) -> str:
        return f"OrgRelationRef({self.relation!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, OrgRelationRef) and other.relation == self.relation

    def __hash__(self) -> int:
        return hash(self.relation)

    @property
    def namespace(self) -> str:
        return self._namespace

    @property
    def name(self) -> str:
        return self._name

    @property
    def relation(self) -> str:
        """The relation's name on ``org``: ``<namespace>:<name>``."""
        return f"{self._namespace}:{self._name}"

    def tuple_for(self, subject: str) -> str:
        """The tuple granting this relation to ``subject`` (``group:td#member``, ``user:<iss>|<sub>``...)."""
        return f"org:self#{self.relation}@{subject}"
