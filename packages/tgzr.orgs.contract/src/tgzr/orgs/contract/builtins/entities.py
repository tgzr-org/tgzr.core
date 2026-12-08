"""The ``entities`` builtin's contract (V3-D15, V3-D36; entities-and-access.md).

An org holds a tree of typed entities (``project`` → … → ``task``). Each entity
event's access object is the entity itself (``entity:<id>``). Modules extend an
entity type with their own aggregate keyed by the entity id ("entity extension").
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel, Field
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoPayload, QueryRef

__all__ = [
    "ORG_PARENT",
    "PATH_SEPARATOR",
    "TYPE_NAME_PATTERN",
    "ArchiveEntity",
    "ChangeAttributes",
    "ChangeStatus",
    "ChildrenParams",
    "CreateEntity",
    "DefineEntityType",
    "EntityArchived",
    "EntityAttributesChanged",
    "EntityCreated",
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
    "change_attributes",
    "change_status",
    "children",
    "create_entity",
    "define_type",
    "entity_types",
    "get_entity",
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


class CreateEntity(BaseModel):
    type: str = Field(pattern=TYPE_NAME_PATTERN)
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(default="", max_length=200)
    parent_id: str | None = Field(default=None, description="None: directly under the org")
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])
    status: str = Field(default="", max_length=50)


class RenameEntity(BaseModel):
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(default="", max_length=200)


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


class SearchParams(BaseModel):
    text: str = Field(min_length=1, max_length=100, description="Matches code or name (case-insensitive)")
    type: str | None = Field(default=None, description="Only the entities of this type")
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
    """An entity of the org, as NiceApps, DCC plugins and scripts hold it (V3-D51).

    ``path`` is readable: the codes from the root to the entity, joined by
    :data:`PATH_SEPARATOR`. It is not :attr:`EntityRow.path` (ids). Fields the
    holder does not know yet are empty strings (a DCC started with only the id).
    """

    id: str
    type: str = ""
    code: str = ""
    path: str = ""
    name: str = ""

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
        return cls.from_json({k: _field(row, k) for k in ("id", "type", "code", "name")} | {"path": path})

    @classmethod
    def from_path(cls, rows: Sequence[EntityRow | Mapping[str, Any]]) -> EntityRef:
        """From an ``entities.path`` result (root first, the entity last)."""
        if not rows:
            raise ValueError("an empty entities.path result names no entity")
        return cls.from_row(rows[-1], PATH_SEPARATOR.join(_field(r, "code") for r in rows))


def _field(row: Any, name: str) -> str:
    value: Any = cast("Mapping[str, Any]", row).get(name) if isinstance(row, Mapping) else getattr(row, name, None)
    return "" if value is None else str(value)
