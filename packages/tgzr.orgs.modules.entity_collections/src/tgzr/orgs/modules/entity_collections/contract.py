"""The entity_collections module's contract (V3-D66, entity-collections.md): importable without
the org (V3-D10), Python 3.10 and up (it runs inside native apps too).

**Entity collections** are ordered, typed lists of chosen entities, bound to an entity (their
root) and cascading down its subtree: each entity below the root may add, remove and move
members, and set the collection's and the members' attributes, for itself and its subtree.
**Entity views** are saved searches, computed under the entity they are seen from.

A collection's type comes from a module's contract::

    class Review(BaseModel):            # the collection's attributes
        due: date | None = None

    class ReviewItem(BaseModel):        # each member's attributes
        status: Literal["todo", "ok", "retake"] = "todo"

    review = EntityCollectionType[Review, ReviewItem]("dailies.review", title="Review", accepts=("shot",))

and is contributed to the org by its module
(``contributes={"entity_collections.types": [contract.review]}``). This module ships
:data:`basic`. Clients use ``tgzr.libs.entity_collections``; reactors follow the events below.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Annotated, Any, ClassVar, Generic, Literal, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator
from tgzr.orgs.contract import CommandRef, DomainEvent, NoParams, NoPayload, QueryRef
from tgzr.orgs.contract.builtins.entities import AttributeFilter, EntityFilter, EntityRow
from tgzr.orgs.contract.builtins.settings import FieldSource

__all__ = [
    "MAX_MEMBERS",
    "MAX_OPERATIONS",
    "MAX_GROUP_BY",
    "MAX_VIEW_RESULTS",
    "NAMESPACE",
    "PERM_READ",
    "PERM_WRITE",
    "REASONS",
    "Add",
    "After",
    "Anchor",
    "AttributeColumn",
    "AttributesSet",
    "AttributesUnset",
    "BasicItem",
    "Before",
    "Cell",
    "ChangeLevel",
    "CollectionColumn",
    "CollectionContents",
    "ContentsParams",
    "CreateEntityCollection",
    "CreateEntityView",
    "EntityCollectionCreated",
    "EntityCollectionDeleted",
    "EntityCollectionRef",
    "EntityCollectionRenamed",
    "EntityCollectionType",
    "EntityColumn",
    "EntityViewColumnsChanged",
    "EntityViewGroupByChanged",
    "EntityViewCreated",
    "EntityViewCriteria",
    "EntityViewCriteriaChanged",
    "EntityViewDeleted",
    "EntityViewRef",
    "EntityViewRenamed",
    "IgnoredItem",
    "InCollection",
    "LevelEvent",
    "LevelRow",
    "LevelsParams",
    "ListParams",
    "ListedRow",
    "MemberAttributes",
    "MemberAttributesSet",
    "MemberAttributesUnset",
    "MemberFields",
    "MemberPlacement",
    "MemberRow",
    "MembersAdded",
    "MembersMoved",
    "MembersRemoved",
    "Move",
    "NoAttributes",
    "Operation",
    "Remove",
    "RenameEntityCollection",
    "RenameEntityView",
    "SetAttributes",
    "SetMemberAttributes",
    "SetViewColumns",
    "SetViewGroupBy",
    "SetViewCriteria",
    "SettingsColumn",
    "TypeRow",
    "UnsetAttributes",
    "UnsetMemberAttributes",
    "ViewColumn",
    "ViewContents",
    "ViewContentsParams",
    "ViewTable",
    "ViewTableParams",
    "ViewTableRow",
    "basic",
    "change_level",
    "check_model",
    "contents",
    "create_collection",
    "create_view",
    "delete_collection",
    "delete_view",
    "levels",
    "list_",
    "rename_collection",
    "rename_view",
    "set_view_columns",
    "set_view_group_by",
    "set_view_criteria",
    "typed_attributes",
    "types",
    "view_contents",
    "view_table",
]

NAMESPACE = "entity_collections"
PERM_READ = "entity_collections:read"
PERM_WRITE = "entity_collections:write"

MAX_OPERATIONS = 1_000  # operations in one change command
MAX_MEMBERS = 10_000  # members in what an entity sees of a collection
MAX_VIEW_RESULTS = 10_000  # entities a view gives
MAX_GROUP_BY = 5  # nested groups in a view's table
MAX_COLUMNS = 50  # columns in a view's table

# Stable names of the refusals (the problem's ``reason`` member): clients raise their own
# exception for each (tgzr.libs.entity_collections).
REASONS = (
    "entity_type_not_accepted",
    "member_outside_root",
    "already_member",
    "not_a_member",
    "anchor_not_a_member",
    "level_outside_root",
    "unknown_collection_type",
    "type_not_installed",
    "collection_not_found",
    "view_not_found",
    "source_not_visible",
    "name_taken",
    "too_many_members",
    "view_too_large",
    "unknown_entity",
    "unknown_field",
    "invalid_value",
)

_TYPE_NAME = re.compile(r"^[a-z][a-z0-9_]{1,40}\.[a-z][a-z0-9_]{0,40}$")

A = TypeVar("A", bound=BaseModel)
M = TypeVar("M", bound=BaseModel)


# -- types ------------------------------------------------------------------------------------


def check_model(owner: str, model: type[BaseModel]) -> None:
    """The settings rules (V3-D49): every field has a default, no extra fields, a JSON Schema.
    Raises ``TypeError`` naming the field."""
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise TypeError(f"{owner}: expected a pydantic model class, got {model!r}")
    for name, info in model.model_fields.items():
        if info.is_required():
            raise TypeError(f"{owner}: field {name} of {model.__name__} has no default (every field needs one)")
    if model.model_config.get("extra") == "allow":
        raise TypeError(f"{owner}: {model.__name__} must not allow extra fields")
    try:
        model.model_json_schema()
    except Exception as e:  # noqa: BLE001 - a field type pydantic cannot describe
        raise TypeError(f"{owner}: no JSON Schema for {model.__name__} ({e})") from e


_SPECIALIZED: dict[tuple[type[BaseModel], type[BaseModel]], type] = {}


class EntityCollectionType(Generic[A, M]):
    """A collection type: ``EntityCollectionType[Attributes, Member](name, title=..., accepts=...)``.

    ``A`` types the collection's attributes, ``M`` each member's; both follow the settings
    rules (:func:`check_model`). ``name`` is ``<module namespace>.<name>`` of the module that
    contributes it; ``accepts`` lists entity type names (empty: every type). The same object
    types the org's checks, the client API (``tgzr.libs.entity_collections``) and reactors."""

    __slots__ = ("accepts", "description", "icon", "name", "title")
    _attributes_model: ClassVar[type[BaseModel] | None] = None
    _member_model: ClassVar[type[BaseModel] | None] = None

    def __class_getitem__(cls, item: Any) -> Any:
        items = item if isinstance(item, tuple) else (item,)
        if any(isinstance(i, TypeVar) or i is Any for i in items):
            return cls  # an annotation (EntityCollectionType[A, M]), not a declaration
        if len(items) != 2:
            raise TypeError("write EntityCollectionType[AttributesModel, MemberModel]")
        attributes, member = items
        check_model("EntityCollectionType attributes", attributes)
        check_model("EntityCollectionType member", member)
        key = (attributes, member)
        cached = _SPECIALIZED.get(key)
        if cached is None:
            label = f"{cls.__name__}[{attributes.__qualname__}, {member.__qualname__}]"
            cached = type(
                label,
                (cls,),
                {
                    "__slots__": (),
                    "__module__": cls.__module__,
                    "__qualname__": label,
                    "_attributes_model": attributes,
                    "_member_model": member,
                },
            )
            _SPECIALIZED[key] = cached
        return cached

    def __init__(
        self, name: str, *, title: str, accepts: Sequence[str] = (), description: str = "", icon: str = ""
    ) -> None:
        if type(self)._attributes_model is None:
            raise TypeError(
                f"EntityCollectionType({name!r}) has no models: write EntityCollectionType[Attributes, Member]({name!r})"
            )
        if not _TYPE_NAME.match(name):
            raise ValueError(f"collection type {name!r}: expected '<module namespace>.<name>' (lowercase, digits, _)")
        if isinstance(accepts, str):
            raise TypeError(f"collection type {name}: accepts is a list of entity type names, not one name")
        self.name = name
        self.title = title
        self.accepts: tuple[str, ...] = tuple(accepts)
        self.description = description
        self.icon = icon

    def __repr__(self) -> str:
        return f"{type(self).__qualname__}({self.name!r})"

    @property
    def namespace(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def attributes_model(self) -> type[A]:
        return cast(type[A], type(self)._attributes_model)

    @property
    def member_model(self) -> type[M]:
        return cast(type[M], type(self)._member_model)

    def accepts_type(self, entity_type: str) -> bool:
        return not self.accepts or entity_type in self.accepts

    def ref(self, collection_id: str, name: str = "") -> EntityCollectionRef[A, M]:
        """A typed reference to one collection of this type (the type is checked on first use)."""
        return EntityCollectionRef(collection_id, self, name)

    def members_where(
        self,
        source: EntityCollectionRef[A, M] | str,
        *,
        collection: Mapping[str, Any] | None = None,
        where: Sequence[AttributeFilter] = (),
        **members: Any,
    ) -> InCollection:
        """A view criterion: the members of ``source`` (a collection of this type) whose member
        attributes equal ``members`` (checked against the member model now) and pass ``where``;
        ``collection``: equalities the collection's own attributes must meet::

            criteria = EntityViewCriteria(in_collections=[review.members_where(week50, status="retake")])
        """
        source_id = source if isinstance(source, str) else source.id
        if not isinstance(source, str) and source.type is not None and source.type.name != self.name:
            raise TypeError(f"{source_id} is a {source.type.name} collection, not a {self.name} one")
        return InCollection(
            collection_id=source_id,
            member_attributes=[*_equalities(self.member_model, members, self.name), *where],
            attributes=_equalities(self.attributes_model, collection or {}, self.name),
        )


def _equalities(model: type[BaseModel], values: Mapping[str, Any], owner: str) -> list[AttributeFilter]:
    out: list[AttributeFilter] = []
    for name, value in values.items():
        info = model.model_fields.get(name)
        if info is None:
            known = ", ".join(model.model_fields) or "none"
            raise ValueError(f"{owner}: {model.__name__} has no field {name!r} (fields: {known})")
        adapter: TypeAdapter[Any] = TypeAdapter(cast(Any, info.annotation))
        try:
            checked = adapter.validate_python(value)
        except ValidationError as e:
            raise ValueError(f"{owner}: {name}={value!r}: {e.errors()[0]['msg']}") from None
        out.append(AttributeFilter(path=name, op="eq", value=adapter.dump_python(checked, mode="json")))
    return out


class EntityCollectionRef(Generic[A, M]):
    """A reference to one collection, carrying its type (None: untyped, generic tools)."""

    __slots__ = ("id", "name", "type")

    def __init__(self, collection_id: str, type: EntityCollectionType[A, M] | None, name: str = "") -> None:  # noqa: A002
        self.id = collection_id
        self.type = type
        self.name = name

    def __repr__(self) -> str:
        what = self.type.name if self.type is not None else "untyped"
        return f"EntityCollectionRef({self.id!r}, {what}{', ' + repr(self.name) if self.name else ''})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EntityCollectionRef) and other.id == self.id

    def __hash__(self) -> int:
        return hash(("collection", self.id))


class EntityViewRef:
    """A reference to one entity view."""

    __slots__ = ("id", "name")

    def __init__(self, view_id: str, name: str = "") -> None:
        self.id = view_id
        self.name = name

    def __repr__(self) -> str:
        return f"EntityViewRef({self.id!r}{', ' + repr(self.name) if self.name else ''})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EntityViewRef) and other.id == self.id

    def __hash__(self) -> int:
        return hash(("view", self.id))


class NoAttributes(BaseModel):
    """A collection type without collection attributes."""

    model_config = ConfigDict(extra="forbid")


class BasicItem(BaseModel):
    """A member of a :data:`basic` collection."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["todo", "in_progress", "done", "cancel"] = "todo"
    notes: str = ""


basic = EntityCollectionType[NoAttributes, BasicItem](
    "entity_collections.basic",
    title="Basic",
    description="Any entities, each with a status (todo, in progress, done, cancel) and notes",
    icon="checklist",
)


def typed_attributes(event: AttributesSet, collection_type: EntityCollectionType[A, M]) -> A:
    """An ``AttributesSet`` event's values as the type's attributes model (only the given fields
    are set: ``model_fields_set``)."""
    if event.collection_type != collection_type.name:
        raise TypeError(f"the event is about a {event.collection_type} collection, not {collection_type.name}")
    return collection_type.attributes_model.model_validate(event.values)


# -- operations ---------------------------------------------------------------------------------


class Before(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    before: str


class After(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    after: str


Anchor = Literal["first", "last"] | Before | After
"""Where a member goes: ``"first"``, ``"last"``, ``{"before": id}`` or ``{"after": id}``;
never an index (it would break as soon as a level above changed)."""


class _Op(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SetAttributes(_Op):
    op: Literal["set_attributes"] = "set_attributes"
    values: dict[str, Any] = Field(min_length=1)


class UnsetAttributes(_Op):
    op: Literal["unset_attributes"] = "unset_attributes"
    fields: list[str] = Field(min_length=1)


class Add(_Op):
    op: Literal["add"] = "add"
    entity_id: str
    anchor: Anchor = "last"


class Remove(_Op):
    op: Literal["remove"] = "remove"
    entity_id: str


class Move(_Op):
    op: Literal["move"] = "move"
    entity_id: str
    anchor: Anchor


class SetMemberAttributes(_Op):
    op: Literal["set_member_attributes"] = "set_member_attributes"
    entity_id: str
    values: dict[str, Any] = Field(min_length=1)


class UnsetMemberAttributes(_Op):
    op: Literal["unset_member_attributes"] = "unset_member_attributes"
    entity_id: str
    fields: list[str] = Field(min_length=1)


Operation = Annotated[
    SetAttributes | UnsetAttributes | Add | Remove | Move | SetMemberAttributes | UnsetMemberAttributes,
    Field(discriminator="op"),
]


# -- view criteria and columns ------------------------------------------------------------------


class InCollection(BaseModel):
    """A view criterion: the members of a collection (folded at the entity the view is seen
    from) whose member attributes pass ``member_attributes``; when the collection's own
    attributes do not pass ``attributes``, nothing matches. The collection's root must be the
    view's root or one of its ancestors."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    collection_id: str
    member_attributes: list[AttributeFilter] = Field(default_factory=list[AttributeFilter], max_length=20)
    attributes: list[AttributeFilter] = Field(default_factory=list[AttributeFilter], max_length=20)


class EntityViewCriteria(EntityFilter):
    """A view's criteria: an :class:`~tgzr.orgs.contract.builtins.entities.EntityFilter`
    always applied below the entity the view is seen from (its descendants, not itself), plus
    ``in_collections`` (all must hold). ``order_by`` also takes ``collection``: the first
    source collection's order. Default order: ``path``, then ``code``."""

    in_collections: list[InCollection] = Field(default_factory=list[InCollection], max_length=5)

    @classmethod
    def _order_key_ok(cls, key: str) -> bool:
        return key == "collection" or super()._order_key_ok(key)

    @model_validator(mode="after")
    def _collection_order(self) -> EntityViewCriteria:
        if "collection" in (self.order_by or ()) and not self.in_collections:
            raise ValueError("order_by 'collection' needs a source collection (in_collections)")
        return self


class _Column(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    title: str = Field(default="", max_length=100)


class EntityColumn(_Column):
    """The entity's own field; editing writes the entity (rename, status). ``path`` is the
    readable path (codes from the org's top level, ``"/"`` between, no spaces), never editable."""

    kind: Literal["entity"] = "entity"
    field: Literal["code", "name", "type", "status", "path"]


class AttributeColumn(_Column):
    """A field of the entity's ``attributes`` (dotted path); editing writes the entity."""

    kind: Literal["attribute"] = "attribute"
    path: str = Field(pattern=r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$", max_length=200)


class SettingsColumn(_Column):
    """A settings key's field, effective for the entity; editing sets it at the entity."""

    kind: Literal["settings"] = "settings"
    key: str
    field: str


class CollectionColumn(_Column):
    """A collection's member attribute for the entity (empty when it is not a member);
    editing writes the collection's level at the entity the view is seen from."""

    kind: Literal["collection"] = "collection"
    collection_id: str
    field: str


ViewColumn = Annotated[EntityColumn | AttributeColumn | SettingsColumn | CollectionColumn, Field(discriminator="kind")]


# -- events --------------------------------------------------------------------------------------


class EntityCollectionCreated(DomainEvent):
    """``members`` and ``attributes`` are the root's first changes (the fold starts with them)."""

    TOPIC = "entity_collections.EntityCollection.Created"
    type: str
    root_id: str
    name: str
    description: str = ""
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])
    members: list[str] = Field(default_factory=list[str])


class EntityCollectionRenamed(DomainEvent):
    TOPIC = "entity_collections.EntityCollection.Renamed"
    type: str
    root_id: str
    name: str
    description: str = ""


class EntityCollectionDeleted(DomainEvent):
    TOPIC = "entity_collections.EntityCollection.Deleted"
    type: str
    root_id: str
    name: str


class LevelEvent(DomainEvent):
    """What every level event carries: the collection, its type and root, the level's entity."""

    collection_id: str
    collection_type: str
    root_id: str
    entity_id: str


class AttributesSet(LevelEvent):
    TOPIC = "entity_collections.Level.AttributesSet"
    values: dict[str, Any]


class AttributesUnset(LevelEvent):
    TOPIC = "entity_collections.Level.AttributesUnset"
    fields: list[str]


class MemberPlacement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    entity_id: str
    anchor: Anchor = "last"


class MembersAdded(LevelEvent):
    TOPIC = "entity_collections.Level.MembersAdded"
    members: list[MemberPlacement]


class MembersRemoved(LevelEvent):
    TOPIC = "entity_collections.Level.MembersRemoved"
    members: list[str]


class MembersMoved(LevelEvent):
    TOPIC = "entity_collections.Level.MembersMoved"
    members: list[MemberPlacement]


class MemberAttributes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    entity_id: str
    values: dict[str, Any]


class MemberFields(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    entity_id: str
    fields: list[str]


class MemberAttributesSet(LevelEvent):
    TOPIC = "entity_collections.Level.MemberAttributesSet"
    members: list[MemberAttributes]


class MemberAttributesUnset(LevelEvent):
    TOPIC = "entity_collections.Level.MemberAttributesUnset"
    members: list[MemberFields]


class EntityViewCreated(DomainEvent):
    TOPIC = "entity_collections.EntityView.Created"
    root_id: str
    name: str
    description: str = ""
    criteria: dict[str, Any]
    columns: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    group_by: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])


class EntityViewRenamed(DomainEvent):
    TOPIC = "entity_collections.EntityView.Renamed"
    root_id: str
    name: str
    description: str = ""


class EntityViewCriteriaChanged(DomainEvent):
    TOPIC = "entity_collections.EntityView.CriteriaChanged"
    root_id: str
    criteria: dict[str, Any]


class EntityViewColumnsChanged(DomainEvent):
    TOPIC = "entity_collections.EntityView.ColumnsChanged"
    root_id: str
    columns: list[dict[str, Any]]


class EntityViewGroupByChanged(DomainEvent):
    """The view's default grouping (each user may group otherwise in the app)."""

    TOPIC = "entity_collections.EntityView.GroupByChanged"
    root_id: str
    group_by: list[dict[str, Any]]


class EntityViewDeleted(DomainEvent):
    TOPIC = "entity_collections.EntityView.Deleted"
    root_id: str
    name: str


# -- commands ----------------------------------------------------------------------------------------

_NAME = Field(min_length=1, max_length=200, description="Unique (without case) on its root")
_DESCRIPTION = Field(default="", max_length=2000)


class CreateEntityCollection(BaseModel):
    type: str = Field(description="An installed collection type (EntityCollectionType.name)")
    root_id: str = Field(description="The entity it is bound to; members are in its subtree")
    name: str = _NAME
    description: str = _DESCRIPTION
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any], description="Given fields of the type's model")
    members: list[str] = Field(default_factory=list[str], max_length=MAX_MEMBERS, description="In order")


class RenameEntityCollection(BaseModel):
    name: str = _NAME
    description: str = _DESCRIPTION


class ChangeLevel(BaseModel):
    """Changes at one level (an entity in the collection's root subtree, the root included),
    applied in order and atomically."""

    collection_id: str
    entity_id: str
    operations: list[Operation] = Field(min_length=1, max_length=MAX_OPERATIONS)


class CreateEntityView(BaseModel):
    root_id: str = Field(description="The entity it is bound to; seen from there and below")
    name: str = _NAME
    description: str = _DESCRIPTION
    criteria: EntityViewCriteria = Field(default_factory=EntityViewCriteria)
    columns: list[ViewColumn] = Field(default_factory=list[ViewColumn], max_length=50)
    group_by: list[ViewColumn] = Field(default_factory=list[ViewColumn], max_length=MAX_GROUP_BY)


class RenameEntityView(BaseModel):
    name: str = _NAME
    description: str = _DESCRIPTION


class SetViewCriteria(BaseModel):
    criteria: EntityViewCriteria


class SetViewColumns(BaseModel):
    columns: list[ViewColumn] = Field(max_length=MAX_COLUMNS)


class SetViewGroupBy(BaseModel):
    """The view's default grouping: nested, outermost first; empty: not grouped."""

    group_by: list[ViewColumn] = Field(max_length=MAX_GROUP_BY)


# -- queries ------------------------------------------------------------------------------------------


class TypeRow(BaseModel):
    name: str
    title: str
    description: str = ""
    icon: str = ""
    module: str
    accepts: list[str]
    attributes_schema: dict[str, Any]
    member_schema: dict[str, Any]


class ListParams(BaseModel):
    entity_id: str
    kind: Literal["collection", "view"] | None = None
    containing: str | None = Field(default=None, description="Only those holding this entity")
    type: str | None = Field(default=None, description="Only collections of this type")
    scope: Literal["inherited", "subtree"] = Field(
        default="inherited", description="inherited: bound to the entity or an ancestor; subtree: also below it"
    )


class ListedRow(BaseModel):
    id: str
    kind: Literal["collection", "view"]
    name: str
    description: str = ""
    root_id: str
    root_code: str = ""
    type: str | None = None  # collections only
    type_title: str = ""
    type_installed: bool = True


class ContentsParams(BaseModel):
    collection_id: str
    entity_id: str = Field(description="The entity it is seen from: the root or below")


class IgnoredItem(BaseModel):
    """Something the fold skipped (``level``: None for a level the caller may not read)."""

    level: str | None
    label: str
    what: str
    reason: str


class MemberRow(BaseModel):
    entity: EntityRow
    attributes: dict[str, Any]
    sources: dict[str, FieldSource] = Field(default_factory=dict[str, FieldSource])
    added_by: FieldSource


class CollectionContents(BaseModel):
    id: str
    type: str
    type_installed: bool = True
    name: str
    description: str = ""
    root_id: str
    entity_id: str
    attributes: dict[str, Any]
    attribute_sources: dict[str, FieldSource] = Field(default_factory=dict[str, FieldSource])
    members: list[MemberRow]
    hidden: int = 0  # members the caller may not read
    ignored: list[IgnoredItem] = Field(default_factory=list[IgnoredItem])


class LevelsParams(BaseModel):
    collection_id: str
    entity_id: str


class LevelRow(BaseModel):
    level: str | None
    label: str
    operations: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    attributes: dict[str, Any] = Field(default_factory=dict[str, Any])
    member_attributes: dict[str, dict[str, Any]] = Field(default_factory=dict[str, dict[str, Any]])
    changed_by: str | None = None
    changed_by_name: str | None = Field(default=None, description="The member's display name (None: not a member)")
    changed_at: datetime | None = None


class LevelHistoryParams(BaseModel):
    collection_id: str
    entity_id: str = Field(description="The level: the collection's root or below it")


class LevelChange(BaseModel):
    """One change made at a level, as its event says: ``kind`` is the event's name
    (``MembersAdded``, ``AttributesSet``...; at the root, the collection's ``Created`` first)
    and ``data`` its fields (entity ids, values) without the level's own ids."""

    at: datetime
    by: str  # the actor, <issuer>|<subject>
    by_name: str | None = Field(default=None, description="The member's display name (None: not a member)")
    kind: str
    data: dict[str, Any] = Field(default_factory=dict[str, Any])


class ViewContentsParams(BaseModel):
    view_id: str
    entity_id: str = Field(description="The entity it is seen from: the root or below")


class ViewTableParams(ViewContentsParams):
    columns: list[ViewColumn] | None = Field(
        default=None, max_length=MAX_COLUMNS, description="Show otherwise than the view (None: the view's columns)"
    )
    group_by: list[ViewColumn] | None = Field(
        default=None, max_length=MAX_GROUP_BY, description="Group otherwise than the view (None: the view's group_by)"
    )


class ViewContents(BaseModel):
    id: str
    name: str
    description: str = ""
    root_id: str
    entity_id: str
    criteria: EntityViewCriteria
    columns: list[ViewColumn] = Field(default_factory=list[ViewColumn])
    group_by: list[ViewColumn] = Field(default_factory=list[ViewColumn], description="The view's default grouping")
    entities: list[EntityRow]
    hidden: int = 0  # matches the caller may not read
    problems: list[str] = Field(default_factory=list[str])


class Cell(BaseModel):
    value: Any = None
    present: bool = True  # False: no value (not a member of the column's collection, no such attribute)
    source: FieldSource | None = None
    editable: bool = False
    addable: bool = Field(
        default=False,
        description="A collection column's row that is not a member and that the caller may add (at the entity "
        "the view is seen from): a client offers to add it before editing",
    )


class ViewTableRow(BaseModel):
    entity: EntityRow
    cells: list[Cell]
    groups: list[Cell] = Field(default_factory=list[Cell], description="One per grouped_by column")


class ViewTable(ViewContents):
    """A view's contents with its columns' values: one row per entity, one cell per shown
    column (``shown_columns``: the params' ``columns``, else the view's). Grouped
    (``grouped_by``: the params' ``group_by``, else the view's), the rows are ordered by their
    group values, outermost first (empty values last), the view's order within."""

    shown_columns: list[ViewColumn] = Field(default_factory=list[ViewColumn])
    grouped_by: list[ViewColumn] = Field(default_factory=list[ViewColumn])
    rows: list[ViewTableRow] = Field(default_factory=list[ViewTableRow])


create_collection = CommandRef[CreateEntityCollection]("entity_collections.EntityCollection.create", creates=True)
rename_collection = CommandRef[RenameEntityCollection]("entity_collections.EntityCollection.rename")
delete_collection = CommandRef[NoPayload]("entity_collections.EntityCollection.delete")
change_level = CommandRef[ChangeLevel]("entity_collections.Level.change", creates=True)
create_view = CommandRef[CreateEntityView]("entity_collections.EntityView.create", creates=True)
rename_view = CommandRef[RenameEntityView]("entity_collections.EntityView.rename")
set_view_criteria = CommandRef[SetViewCriteria]("entity_collections.EntityView.set_criteria")
set_view_columns = CommandRef[SetViewColumns]("entity_collections.EntityView.set_columns")
set_view_group_by = CommandRef[SetViewGroupBy]("entity_collections.EntityView.set_group_by")
delete_view = CommandRef[NoPayload]("entity_collections.EntityView.delete")

types = QueryRef[NoParams, list[TypeRow]]("entity_collections.types")
list_ = QueryRef[ListParams, list[ListedRow]]("entity_collections.list")
contents = QueryRef[ContentsParams, CollectionContents]("entity_collections.contents")
levels = QueryRef[LevelsParams, list[LevelRow]]("entity_collections.levels")
level_history = QueryRef[LevelHistoryParams, list[LevelChange]]("entity_collections.level_history")
view_contents = QueryRef[ViewContentsParams, ViewContents]("entity_collections.view_contents")
view_table = QueryRef[ViewTableParams, ViewTable]("entity_collections.view_table")
