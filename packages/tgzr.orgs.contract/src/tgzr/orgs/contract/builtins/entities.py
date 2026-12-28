"""The ``entities`` builtin's contract (V3-D15, V3-D36; entities-and-access.md).

An org holds a tree of typed entities (``project`` → … → ``task``). Each entity
event's access object is the entity itself (``entity:<id>``). Modules extend an
entity type with their own aggregate keyed by the entity id ("entity extension").
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoPayload, QueryRef

__all__ = [
    "ORG_PARENT",
    "PATH_CHAR",
    "PATH_SEPARATOR",
    "TYPE_NAME_PATTERN",
    "ORDER_KEYS",
    "ArchiveEntity",
    "AttributeFilter",
    "AttributeOp",
    "ChangeAttributes",
    "ChangeStatus",
    "ChildrenParams",
    "CreateEntity",
    "DefineEntityType",
    "EntityArchived",
    "EntityAttributesChanged",
    "EntityCreated",
    "EntityFilter",
    "EntityMoved",
    "EntityRef",
    "EntityRenamed",
    "EntityRestored",
    "EntityRow",
    "EntityStatusChanged",
    "EntityTypeChanged",
    "EntityTypeDefined",
    "EntityTypeRemoved",
    "EntityTypeRow",
    "GetEntityParams",
    "MoveEntity",
    "PathParams",
    "RenameEntity",
    "SearchParams",
    "UpdateEntityType",
    "archive_entity",
    "attribute_at",
    "change_attributes",
    "change_status",
    "children",
    "create_entity",
    "define_type",
    "entity_types",
    "get_entity",
    "has_attribute",
    "move_entity",
    "path",
    "remove_type",
    "rename_entity",
    "restore_entity",
    "search",
    "update_type",
]

# The root's "type" in allowed_parents.
ORG_PARENT = "org"
TYPE_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"

# -- events ------------------------------------------------------------------------------


class EntityTypeDefined(DomainEvent):
    TOPIC = "entities.EntityType.Defined"
    name: str
    title: str
    icon: str = ""
    allowed_parents: list[str]
    attributes_schema: dict[str, Any] = Field(default_factory=dict[str, Any])
    code_pattern: str | None = None


class EntityTypeChanged(DomainEvent):
    TOPIC = "entities.EntityType.Changed"
    title: str
    icon: str = ""
    allowed_parents: list[str]
    attributes_schema: dict[str, Any] = Field(default_factory=dict[str, Any])
    code_pattern: str | None = None


class EntityTypeRemoved(DomainEvent):
    TOPIC = "entities.EntityType.Removed"


class EntityCreated(DomainEvent):
    TOPIC = "entities.Entity.Created"
    type: str
    code: str
    name: str
    parent_id: str | None  # None: the org root
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])
    status: str = ""


class EntityRenamed(DomainEvent):
    TOPIC = "entities.Entity.Renamed"
    code: str
    name: str


class EntityMoved(DomainEvent):
    TOPIC = "entities.Entity.Moved"
    parent_id: str | None
    old_parent_id: str | None


class EntityAttributesChanged(DomainEvent):
    TOPIC = "entities.Entity.AttributesChanged"
    attributes: dict[str, Any]


class EntityStatusChanged(DomainEvent):
    TOPIC = "entities.Entity.StatusChanged"
    status: str


class EntityArchived(DomainEvent):
    TOPIC = "entities.Entity.Archived"


class EntityRestored(DomainEvent):
    TOPIC = "entities.Entity.Restored"


# -- commands ----------------------------------------------------------------------------


class DefineEntityType(BaseModel):
    name: str = Field(pattern=TYPE_NAME_PATTERN)
    title: str = Field(min_length=1, max_length=100)
    icon: str = Field(default="", max_length=100)
    allowed_parents: list[str] = Field(min_length=1, description="Type names, or 'org' for the root")
    attributes_schema: dict[str, Any] = Field(default_factory=dict[str, Any], description="JSON Schema of attributes")
    code_pattern: str | None = Field(default=None, max_length=200, description="A regex codes must match")


class UpdateEntityType(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    icon: str = Field(default="", max_length=100)
    allowed_parents: list[str] = Field(min_length=1)
    attributes_schema: dict[str, Any] = Field(default_factory=dict[str, Any])
    code_pattern: str | None = Field(default=None, max_length=200)


PATH_CHAR = "/"
"""Separates the pieces of a path search (``text``, :class:`EntityFilter`): never in an
entity's code or name."""


def _no_path_char(value: str) -> str:
    if PATH_CHAR in value:
        raise ValueError(f"{value!r}: an entity's code or name cannot contain {PATH_CHAR!r} (it separates paths)")
    return value


class CreateEntity(BaseModel):
    type: str = Field(pattern=TYPE_NAME_PATTERN)
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(default="", max_length=200)
    parent_id: str | None = Field(default=None, description="None: directly under the org")
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])
    status: str = Field(default="", max_length=50)

    _no_slash = field_validator("code", "name")(_no_path_char)


class RenameEntity(BaseModel):
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(default="", max_length=200)

    _no_slash = field_validator("code", "name")(_no_path_char)


class MoveEntity(BaseModel):
    parent_id: str | None


class ChangeAttributes(BaseModel):
    attributes: dict[str, Any]


class ChangeStatus(BaseModel):
    status: str = Field(max_length=50)


ArchiveEntity = NoPayload

define_type = CommandRef[DefineEntityType]("entities.EntityType.define", creates=True)
update_type = CommandRef[UpdateEntityType]("entities.EntityType.update")
remove_type = CommandRef[NoPayload]("entities.EntityType.remove")
create_entity = CommandRef[CreateEntity]("entities.Entity.create", creates=True)
rename_entity = CommandRef[RenameEntity]("entities.Entity.rename")
move_entity = CommandRef[MoveEntity]("entities.Entity.move")
change_attributes = CommandRef[ChangeAttributes]("entities.Entity.change_attributes")
change_status = CommandRef[ChangeStatus]("entities.Entity.change_status")
archive_entity = CommandRef[NoPayload]("entities.Entity.archive")
restore_entity = CommandRef[NoPayload]("entities.Entity.restore")

# -- queries -----------------------------------------------------------------------------


class EntityTypeRow(BaseModel):
    id: str
    name: str
    title: str
    icon: str
    allowed_parents: list[str]
    attributes_schema: dict[str, Any]
    code_pattern: str | None


class EntityRow(BaseModel):
    id: str
    type: str
    code: str
    name: str
    parent_id: str | None
    path: str  # materialized: /<root id>/<child id>/.../<id>
    depth: int
    status: str
    archived: bool
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])


class ChildrenParams(BaseModel):
    parent_id: str | None = Field(default=None, description="None: the org's top-level entities")
    type: str | None = None
    include_archived: bool = False


class GetEntityParams(BaseModel):
    id: str


AttributeOp = Literal["eq", "ne", "in", "lt", "le", "gt", "ge", "contains", "exists"]
_MISSING = object()


def attribute_at(attributes: Mapping[str, Any], path: str) -> Any:
    """The value at a dotted ``path`` inside an entity's attributes, or a private marker
    when it is absent (see :meth:`AttributeFilter.matches`)."""
    value: Any = attributes
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return _MISSING
        value = cast(Mapping[str, Any], value)[part]
    return value


def has_attribute(attributes: Mapping[str, Any], path: str) -> bool:
    """Whether the dotted ``path`` is present in an entity's attributes (null counts)."""
    return attribute_at(attributes, path) is not _MISSING


def _comparable(a: Any, b: Any) -> bool:
    numbers = (int, float)
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    return (isinstance(a, numbers) and isinstance(b, numbers)) or (isinstance(a, str) and isinstance(b, str))


class AttributeFilter(BaseModel):
    """A condition on an entity's ``attributes``: ``path`` is dotted (``frame_range.start``).

    - ``eq``, ``ne``: equal or not (an absent attribute is ``ne`` anything);
    - ``in``: equal to one of ``value`` (a list);
    - ``lt``, ``le``, ``gt``, ``ge``: numbers with numbers, strings with strings; anything
      else does not match;
    - ``contains``: a text attribute contains ``value`` (case-insensitive), or a list
      attribute holds it;
    - ``exists``: the attribute is set (not absent, not null)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(pattern=r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$", max_length=200)
    op: AttributeOp = "eq"
    value: Any = None

    @model_validator(mode="after")
    def _check_value(self) -> AttributeFilter:
        if self.op == "in" and not isinstance(self.value, list):
            raise ValueError(f"{self.path}: 'in' needs a list of values")
        if self.op in ("lt", "le", "gt", "ge") and not _comparable(self.value, self.value):
            raise ValueError(f"{self.path}: '{self.op}' needs a number or a text")
        if self.op == "contains" and self.value is None:
            raise ValueError(f"{self.path}: 'contains' needs a value")
        return self

    def matches(self, attributes: Mapping[str, Any]) -> bool:
        found = attribute_at(attributes, self.path)
        if self.op == "exists":
            return found is not _MISSING and found is not None
        if found is _MISSING:
            return self.op == "ne"
        v = self.value
        if self.op == "eq":
            return found == v
        if self.op == "ne":
            return found != v
        if self.op == "in":
            return found in v
        if self.op == "contains":
            if isinstance(found, str) and isinstance(v, str):
                return v.lower() in found.lower()
            return isinstance(found, list) and v in found
        if not _comparable(found, v):
            return False
        return {"lt": found < v, "le": found <= v, "gt": found > v, "ge": found >= v}[self.op]


ORDER_KEYS = ("path", "code", "name", "type", "depth")
_ORDER = re.compile(r"^-?(path|code|name|type|depth|attributes\.[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*)$")


class EntityFilter(BaseModel):
    """Which entities (V3-D66): shared by ``entities.search`` and entity views.

    Every field narrows: ``type`` or ``types``, ``text`` (code or name, case-insensitive; with
    ``/``, a path: see :meth:`path_pieces`),
    ``status``, ``attributes`` (all must match), ``depth`` (levels below the entity searched
    under; None: any). ``order_by``: ``path`` (the tree's order: parents first, siblings by
    code), ``code``, ``name``, ``type``, ``depth``, ``attributes.<path>``; ``-`` first for
    descending. None: the query's own order."""

    model_config = ConfigDict(extra="forbid")

    type: str | None = Field(default=None, description="Only the entities of this type")
    types: list[str] = Field(default_factory=list[str], max_length=50, description="Only these types")
    text: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Matches code or name (case-insensitive); 'px/bob': bob below an entity matching px",
    )
    status: str | None = Field(default=None, max_length=50)
    attributes: list[AttributeFilter] = Field(default_factory=list[AttributeFilter], max_length=20)
    depth: int | None = Field(default=None, ge=1, le=50)
    order_by: list[str] | None = Field(default=None, max_length=5)

    @field_validator("order_by")
    @classmethod
    def _check_order(cls, value: list[str] | None) -> list[str] | None:
        for key in value or ():
            if not cls._order_key_ok(key):
                raise ValueError(
                    f"order_by {key!r}: write path, code, name, type, depth or attributes.<path>, '-' first to reverse"
                )
        return value

    @classmethod
    def _order_key_ok(cls, key: str) -> bool:
        return bool(_ORDER.match(key))

    @property
    def wanted_types(self) -> set[str]:
        """The types asked for (``type`` and ``types``); empty: any type."""
        return set(self.types) | ({self.type} if self.type else set())

    def path_pieces(self) -> list[str]:
        """``text`` split on ``/``, each piece stripped, empty ones dropped (lowercase): the last
        matches the entity's code or name, each other one an ancestor's (any ancestor, any
        order). Without ``/``: ``[text]``. Codes and names never contain ``/``."""
        if self.text is None:
            return []
        return [p for p in (piece.strip().lower() for piece in self.text.split(PATH_CHAR)) if p]

    def matches(self, row: EntityRow, ancestors: Sequence[EntityRow] | None = None) -> bool:
        """Whether ``row`` passes every condition but ``depth`` (which depends on the entity
        searched under). A path ``text`` (with ``/``) needs the entity's ``ancestors`` (a
        :class:`ValueError` without them)."""
        wanted = self.wanted_types
        if wanted and row.type not in wanted:
            return False
        if self.status is not None and row.status != self.status:
            return False
        pieces = self.path_pieces()
        if pieces:
            *above, last = pieces
            if not _names(row, last):
                return False
            if above:
                if ancestors is None:
                    raise ValueError(f"text {self.text!r} is a path: matching it needs the entity's ancestors")
                if not all(any(_names(a, piece) for a in ancestors) for piece in above):
                    return False
        elif self.text is not None:
            return False  # only slashes: nothing to match
        return all(f.matches(row.attributes) for f in self.attributes)


def _names(row: EntityRow, piece: str) -> bool:
    return piece in row.code.lower() or piece in row.name.lower()


class SearchParams(EntityFilter):
    """``entities.search``: an :class:`EntityFilter` below ``under`` (any depth unless
    ``depth``; the whole org without ``under``), a page at a time. Without ``order_by``:
    shallowest first, then by code."""

    under: str | None = Field(
        default=None, description="Only the descendants of this entity (at any depth, not the entity itself)"
    )
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0, description="Rows to skip, for pages (the order is stable)")


class PathParams(BaseModel):
    id: str


entity_types = QueryRef[NoPayload, list[EntityTypeRow]]("entities.types")
children = QueryRef[ChildrenParams, list[EntityRow]]("entities.children")
get_entity = QueryRef[GetEntityParams, EntityRow]("entities.get")
search = QueryRef[SearchParams, list[EntityRow]]("entities.search")
path = QueryRef[PathParams, list[EntityRow]]("entities.path")  # root first, the entity last


# -- a reference to an entity, for clients (V3-D51) ----------------------------------------

PATH_SEPARATOR = " / "  # between the codes of a readable path: "Project X / EP03 / SH010"


@dataclass(frozen=True)
class EntityRef:
    """An entity of the org, as NiceApps, native apps and scripts hold it (V3-D51).

    ``path`` is readable: the codes from the root to the entity, joined by
    :data:`PATH_SEPARATOR`. It is not :attr:`EntityRow.path` (ids). Fields the
    holder does not know yet are empty strings (a native app started with only the id).

    ``attributes`` are the entity's when the reference was made from the org's rows
    (:meth:`from_row`, :meth:`from_path`), ``None`` when they are not known (``{}``: known, and
    there are none). They describe the entity, they do not say which one it is: two
    references are equal whatever their attributes, and :meth:`to_json` leaves them out (a stored
    reference would keep old ones).
    """

    id: str
    type: str = ""
    code: str = ""
    path: str = ""
    name: str = ""
    attributes: Mapping[str, Any] | None = field(default=None, compare=False)

    @property
    def label(self) -> str:
        return self.path or self.code or self.id

    def to_json(self) -> dict[str, str]:
        return {"id": self.id, "type": self.type, "code": self.code, "path": self.path, "name": self.name}

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> EntityRef:
        """From :meth:`to_json`'s form; missing fields are empty, a missing ``id`` is an error."""
        if not data.get("id"):
            raise ValueError(f"an entity reference needs an id, got {dict(data)!r}")
        return cls(
            id=str(data["id"]),
            type=str(data.get("type") or ""),
            code=str(data.get("code") or ""),
            path=str(data.get("path") or ""),
            name=str(data.get("name") or ""),
        )

    @classmethod
    def from_row(cls, row: EntityRow | Mapping[str, Any], path: str = "") -> EntityRef:
        """From an :class:`EntityRow` (or its dict), with a readable ``path`` if known."""
        ref = cls.from_json({k: _field(row, k) for k in ("id", "type", "code", "name")} | {"path": path})
        attributes = row.get("attributes") if isinstance(row, Mapping) else row.attributes
        return ref if attributes is None else replace(ref, attributes=dict(attributes))

    @classmethod
    def from_path(cls, rows: Sequence[EntityRow | Mapping[str, Any]]) -> EntityRef:
        """From an ``entities.path`` result (root first, the entity last)."""
        if not rows:
            raise ValueError("an empty entities.path result names no entity")
        return cls.from_row(rows[-1], PATH_SEPARATOR.join(_field(r, "code") for r in rows))


def _field(row: Any, name: str) -> str:
    value: Any = cast("Mapping[str, Any]", row).get(name) if isinstance(row, Mapping) else getattr(row, name, None)
    return "" if value is None else str(value)
