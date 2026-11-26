"""The ``entities`` builtin's contract (V3-D15, V3-D36; entities-and-access.md).

An org holds a tree of typed entities (``project`` → … → ``task``). Each entity
event's access object is the entity itself (``entity:<id>``). Modules extend an
entity type with their own aggregate keyed by the entity id ("entity extension").
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoPayload, QueryRef

__all__ = [
    "ORG_PARENT",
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
