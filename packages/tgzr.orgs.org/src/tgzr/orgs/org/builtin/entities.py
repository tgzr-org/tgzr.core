"""Built-in ``entities`` module: the org's tree of typed entities (V3-D15, V3-D36).

- ``entities.EntityType``: name, title, icon, allowed parents (type names, or
  ``org`` for the root), an attributes JSON Schema (validated on write) and an
  optional code pattern. New orgs start from the ``minimal`` template:
  ``project`` (parent ``org``) and ``task`` (parent ``project``). Removing a type
  that is in use is refused.
- ``entities.Entity``: type, code, name, parent, attributes, status, archived.
  ``Moved`` is refused when the new parent's type is not allowed or when it
  would make a cycle. Every entity event's access object is ``entity:<id>``.
- Projections: ``entities.tree`` (materialized path, depth) and
  ``entities.ancestors`` (closure table ``(ancestor_id, descendant_id, depth)``,
  depth 0 = the entity itself), which inheritance and row filtering read.

Modules extend an entity type with their own aggregate keyed by the entity id
(the "entity extension" pattern); they never command ``entities.Entity``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    and_,
    delete,
    exists,
    false,
    func,
    insert,
    literal,
    or_,
    select,
    update,
)
from tgzr.orgs.contract import NoPayload
from tgzr.orgs.contract.builtins import entities as contract
from tgzr.orgs.contract.builtins.entities import (
    ORG_PARENT,
    ChangeAttributes,
    ChangeStatus,
    ChildrenParams,
    CreateEntity,
    DefineEntityType,
    EntityFilter,
    EntityRow,
    EntityTypeRow,
    GetEntityParams,
    MoveEntity,
    PathParams,
    RenameEntity,
    SearchParams,
    UpdateEntityType,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.access import ACCESS_EVENT_TYPES, BUILTIN_MODEL, AccessClosure, access_md
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    Module,
    OrgAggregate,
    Projection,
    QueryCtx,
    StatusCheck,
    event,
)

NAMESPACE = "entities"
PERM_READ = "entities:read"
PERM_WRITE = "entities:write"
PERM_ADMIN = "entities:admin"

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",  # the schema version of this module's projections
    publisher="tgzr.orgs.org",
    description="The org's tree of typed entities (built in)",
    permissions={
        PERM_READ: {"entity": "viewer", "org": "member"},
        PERM_WRITE: {"entity": "editor"},
        # entities:admin (types): org admins only (org:self#admin grants everything).
    },
    # Modules typing statuses (module API 2.4, V3-D75): checked on create and change_status.
    extension_points={"status_checks": StatusCheck},
)

TEMPLATES: dict[str, list[DefineEntityType]] = {
    "minimal": [
        # Projects are not root entities: an admin creates a root folder ("Projects") and lets
        # members create projects under it. A project at the top level stays possible for admins.
        DefineEntityType(name="folder", title="Folder", icon="folder_open", allowed_parents=[ORG_PARENT]),
        DefineEntityType(name="project", title="Project", icon="folder", allowed_parents=[ORG_PARENT, "folder"]),
        DefineEntityType(name="task", title="Task", icon="task_alt", allowed_parents=["project"]),
    ],
    "empty": [],
}

_TYPE_NS = uuid.UUID("0b5e8a4c-27f4-4c5b-9b8c-5a1f0a3d6e21")


def type_id(name: str) -> str:
    """Entity types are keyed by name: one aggregate per type name."""
    return str(uuid.uuid5(_TYPE_NS, name))


def entity_object(entity_id: str) -> str:
    return f"entity:{entity_id}"


def entity_on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    """``on=`` helper for entities and entity extensions: the permission is checked on
    the entity whose id is the aggregate's id (``entity:<id>``)."""
    if aggregate_id is None:
        raise ValueError("entity_on needs an existing aggregate; for a creating command use a parent's object")
    return entity_object(aggregate_id)


# -- aggregates ---------------------------------------------------------------------


class EntityType(OrgAggregate):
    TOPIC = "entities.EntityType"

    Defined = contract.EntityTypeDefined
    Changed = contract.EntityTypeChanged
    Removed = contract.EntityTypeRemoved

    @staticmethod
    def create_id(name: str) -> str:
        return type_id(name)

    @event(Defined)
    def __init__(
        self,
        name: str,
        title: str,
        icon: str,
        allowed_parents: list[str],
        attributes_schema: dict[str, Any],
        code_pattern: str | None,
    ) -> None:
        self.name = name
        self.allowed_parents = list(allowed_parents)
        self.attributes_schema = dict(attributes_schema)
        self.code_pattern = code_pattern
        self.removed = False

    @event(Changed)
    def _change(
        self,
        title: str,
        icon: str,
        allowed_parents: list[str],
        attributes_schema: dict[str, Any],
        code_pattern: str | None,
    ) -> None:
        self.allowed_parents = list(allowed_parents)
        self.attributes_schema = dict(attributes_schema)
        self.code_pattern = code_pattern

    @event(Removed)
    def _remove(self) -> None:
        self.removed = True


class Entity(OrgAggregate):
    TOPIC = "entities.Entity"

    Created = contract.EntityCreated
    Renamed = contract.EntityRenamed
    Moved = contract.EntityMoved
    AttributesChanged = contract.EntityAttributesChanged
    StatusChanged = contract.EntityStatusChanged
    Archived = contract.EntityArchived
    Restored = contract.EntityRestored

    def access_object(self) -> str:
        return entity_object(self.id)

    @event(Created)
    def __init__(
        self, type: str, code: str, name: str, parent_id: str | None, attributes: dict[str, Any], status: str
    ) -> None:  # noqa: A002 - the spec's word
        self.type = type
        self.parent_id = parent_id
        self.attributes = dict(attributes)
        self.archived = False

    @event(Renamed)
    def _rename(self, code: str, name: str) -> None:
        pass

    @event(Moved)
    def _move(self, parent_id: str | None, old_parent_id: str | None) -> None:
        self.parent_id = parent_id

    @event(AttributesChanged)
    def _set_attributes(self, attributes: dict[str, Any]) -> None:
        self.attributes = dict(attributes)

    @event(StatusChanged)
    def _set_status(self, status: str) -> None:
        pass

    @event(Archived)
    def _archive(self) -> None:
        self.archived = True

    @event(Restored)
    def _restore(self) -> None:
        self.archived = False


module.aggregate(EntityType, read_permission=PERM_READ)
module.aggregate(Entity, read_permission=PERM_READ)

# -- projections ----------------------------------------------------------------------

# One metadata per projection: a rebuild empties its projection's tables only.
metadata = MetaData()
tree_metadata = MetaData()
entity_types_table = Table(
    "entities_types",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(40), nullable=False, unique=True),
    Column("title", String(100), nullable=False),
    Column("icon", String(100), nullable=False),
    Column("allowed_parents", JSON, nullable=False),
    Column("attributes_schema", JSON, nullable=False),
    Column("code_pattern", String(200), nullable=True),
)
tree = Table(
    "entities_tree",
    tree_metadata,
    Column("id", String(36), primary_key=True),
    Column("type", String(40), nullable=False, index=True),
    Column("code", String(100), nullable=False),
    Column("name", String(200), nullable=False),
    Column("parent_id", String(36), nullable=True, index=True),
    Column("path", String(2000), nullable=False),
    Column("depth", Integer, nullable=False),
    Column("status", String(50), nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("attributes", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Index("ix_entities_tree_path", "path"),
)
ancestors = Table(
    "entities_ancestors",
    tree_metadata,
    Column("ancestor_id", String(36), primary_key=True),
    Column("descendant_id", String(36), primary_key=True),
    Column("depth", Integer, nullable=False),
    Index("ix_entities_ancestors_descendant", "descendant_id", "depth"),
)
# The access closure tables live with the tree they read (one follower, one transaction).
for _t in access_md.sorted_tables:
    _t.to_metadata(tree_metadata)


class TypesProjection(Projection):
    name = "entities.types"
    metadata = metadata
    event_types = frozenset(
        {"entities.EntityType.Defined", "entities.EntityType.Changed", "entities.EntityType.Removed"}
    )

    def handle(self, conn, ev) -> None:
        t = entity_types_table
        d = ev.data
        match ev.event_type:
            case "entities.EntityType.Defined":
                conn.execute(delete(t).where(t.c.name == d["name"]))
                conn.execute(
                    insert(t).values(
                        id=ev.stream_id,
                        name=d["name"],
                        title=d["title"],
                        icon=d.get("icon", ""),
                        allowed_parents=list(d["allowed_parents"]),
                        attributes_schema=dict(d.get("attributes_schema") or {}),
                        code_pattern=d.get("code_pattern"),
                    )
                )
            case "entities.EntityType.Changed":
                conn.execute(
                    update(t)
                    .where(t.c.id == ev.stream_id)
                    .values(
                        title=d["title"],
                        icon=d.get("icon", ""),
                        allowed_parents=list(d["allowed_parents"]),
                        attributes_schema=dict(d.get("attributes_schema") or {}),
                        code_pattern=d.get("code_pattern"),
                    )
                )
            case "entities.EntityType.Removed":
                conn.execute(delete(t).where(t.c.id == ev.stream_id))


class TreeProjection(Projection):
    """``entities.tree`` and ``entities.ancestors`` in one projection: a move
    rewrites both in the same transaction."""

    name = "entities.tree"
    metadata = tree_metadata
    shared_table_prefixes = ("access_",)
    event_types = (
        frozenset(
            {
                "entities.Entity.Created",
                "entities.Entity.Renamed",
                "entities.Entity.Moved",
                "entities.Entity.AttributesChanged",
                "entities.Entity.StatusChanged",
                "entities.Entity.Archived",
                "entities.Entity.Restored",
            }
        )
        | ACCESS_EVENT_TYPES
    )

    def __init__(self) -> None:
        # The access closure index (V3-D17) is kept here, after the tree, in the same
        # transaction: it reads entities_ancestors, so it is never behind the tree.
        self.access = AccessClosure(BUILTIN_MODEL, ancestors)

    def handle(self, conn, ev) -> None:
        self._tree(conn, ev)
        self.access.apply(conn, ev)

    def _tree(self, conn, ev) -> None:
        t, a = tree, ancestors
        eid, d, v = ev.stream_id, ev.data, ev.stream_version
        row = t.c.id == eid
        match ev.event_type:
            case "entities.Entity.Created":
                parent = d.get("parent_id")
                ppath, pdepth = "", -1
                if parent:
                    p = conn.execute(select(t.c.path, t.c.depth).where(t.c.id == parent)).first()
                    if p is not None:
                        ppath, pdepth = p.path, p.depth
                conn.execute(
                    insert(t).values(
                        id=eid,
                        type=d["type"],
                        code=d["code"],
                        name=d.get("name", ""),
                        parent_id=parent,
                        path=f"{ppath}/{eid}",
                        depth=pdepth + 1,
                        status=d.get("status", ""),
                        archived=False,
                        attributes=dict(d.get("attributes") or {}),
                        version=v,
                    )
                )
                conn.execute(insert(a).values(ancestor_id=eid, descendant_id=eid, depth=0))
                if parent:
                    conn.execute(
                        insert(a).from_select(
                            ["ancestor_id", "descendant_id", "depth"],
                            select(a.c.ancestor_id, literal(eid, String), a.c.depth + 1).where(
                                a.c.descendant_id == parent
                            ),
                        )
                    )
            case "entities.Entity.Renamed":
                conn.execute(update(t).where(row).values(code=d["code"], name=d.get("name", ""), version=v))
            case "entities.Entity.AttributesChanged":
                conn.execute(update(t).where(row).values(attributes=dict(d["attributes"]), version=v))
            case "entities.Entity.StatusChanged":
                conn.execute(update(t).where(row).values(status=d["status"], version=v))
            case "entities.Entity.Archived":
                conn.execute(update(t).where(row).values(archived=True, version=v))
            case "entities.Entity.Restored":
                conn.execute(update(t).where(row).values(archived=False, version=v))
            case "entities.Entity.Moved":
                self._move(conn, eid, d.get("parent_id"), v)

    @staticmethod
    def _move(conn, eid: str, new_parent: str | None, version: int) -> None:
        t, a = tree, ancestors
        subtree = [r.descendant_id for r in conn.execute(select(a.c.descendant_id).where(a.c.ancestor_id == eid))]
        # Closure: drop links from outside ancestors to the subtree, then add the new ones.
        outside = select(a.c.ancestor_id).where(a.c.descendant_id == eid, a.c.ancestor_id != eid)
        conn.execute(delete(a).where(a.c.descendant_id.in_(subtree), a.c.ancestor_id.in_(outside.scalar_subquery())))
        if new_parent:
            above = conn.execute(select(a.c.ancestor_id, a.c.depth).where(a.c.descendant_id == new_parent)).all()
            below = conn.execute(select(a.c.descendant_id, a.c.depth).where(a.c.ancestor_id == eid)).all()
            rows = [
                {"ancestor_id": up.ancestor_id, "descendant_id": down.descendant_id, "depth": up.depth + down.depth + 1}
                for up in above
                for down in below
            ]
            if rows:
                conn.execute(insert(a), rows)
        # Tree: parent, then paths and depths of the whole subtree.
        old = conn.execute(select(t.c.path, t.c.depth).where(t.c.id == eid)).first()
        ppath, pdepth = "", -1
        if new_parent:
            p = conn.execute(select(t.c.path, t.c.depth).where(t.c.id == new_parent)).first()
            if p is not None:
                ppath, pdepth = p.path, p.depth
        new_path, shift = f"{ppath}/{eid}", (pdepth + 1) - (old.depth if old else 0)
        conn.execute(update(t).where(t.c.id == eid).values(parent_id=new_parent, version=version))
        if old is not None:
            for r in conn.execute(select(t.c.id, t.c.path, t.c.depth).where(t.c.id.in_(subtree))).all():
                conn.execute(
                    update(t)
                    .where(t.c.id == r.id)
                    .values(path=new_path + r.path[len(old.path) :], depth=r.depth + shift)
                )

    def reset(self, conn) -> None:  # pragma: no cover - the follower empties every table of the metadata
        for table in reversed(tree_metadata.sorted_tables):
            conn.execute(delete(table))


module.projection(TypesProjection())
module.projection(TreeProjection())

# -- validation helpers ----------------------------------------------------------------


def _type(ctx: CommandCtx, name: str) -> EntityType:
    """The type's rules from its aggregate (always current, unlike a projection)."""
    try:
        etype = ctx.load(EntityType, type_id(name))
    except AggregateNotFound:
        raise CommandRejected(f"unknown entity type {name!r}") from None
    if etype.removed:
        raise CommandRejected(f"entity type {name!r} was removed")
    return etype


def _entity(ctx: CommandCtx, entity_id: str) -> Entity:
    try:
        return ctx.load(Entity, entity_id)
    except AggregateNotFound:
        raise CommandRejected(f"unknown entity {entity_id}") from None


def _check_parent(ctx: CommandCtx, type_name: str, parent_id: str | None) -> None:
    allowed = _type(ctx, type_name).allowed_parents
    if parent_id is None:
        if ORG_PARENT not in allowed:
            raise CommandRejected(f"a {type_name} cannot be at the top level (allowed parents: {', '.join(allowed)})")
        return
    parent = _entity(ctx, parent_id)
    if parent.type not in allowed:
        raise CommandRejected(f"a {type_name} cannot be under a {parent.type} (allowed parents: {', '.join(allowed)})")


def _check_code(ctx: CommandCtx, type_name: str, code: str) -> None:
    pattern = _type(ctx, type_name).code_pattern
    if pattern and not re.fullmatch(pattern, code):
        raise CommandRejected(f"code {code!r} does not match the {type_name} pattern {pattern}")


def _check_attributes(ctx: CommandCtx, type_name: str, attributes: dict[str, Any]) -> None:
    schema = _type(ctx, type_name).attributes_schema or {}
    if not schema:
        return
    try:
        import jsonschema  # pyright: ignore[reportMissingModuleSource]
    except ImportError:  # pragma: no cover - the org depends on it
        raise CommandRejected("attribute schemas need the jsonschema package") from None
    try:
        jsonschema.validate(attributes, schema)
    except jsonschema.ValidationError as e:
        raise CommandRejected(f"attributes do not match the {type_name} schema: {e.message}") from None


# -- commands ---------------------------------------------------------------------------


@module.command(contract.define_type, aggregate=EntityType, permission=PERM_ADMIN)
def define_type(ctx: CommandCtx, payload: DefineEntityType) -> EntityType:
    """Add an entity type."""
    try:
        existing = ctx.load(EntityType, type_id(payload.name))
    except AggregateNotFound:
        existing = None
    if existing is not None:
        raise CommandRejected(f"entity type {payload.name!r} already exists")
    if payload.code_pattern:
        re.compile(payload.code_pattern)
    return EntityType(**payload.model_dump())


@module.command(contract.update_type, aggregate=EntityType, permission=PERM_ADMIN)
def update_type(ctx: CommandCtx, etype: EntityType, payload: UpdateEntityType) -> None:
    if etype.removed:
        raise CommandRejected("entity type is removed")
    etype._change(**payload.model_dump())


@module.command(contract.remove_type, aggregate=EntityType, permission=PERM_ADMIN)
def remove_type(ctx: CommandCtx, etype: EntityType, payload: NoPayload) -> None:
    """Remove a type; refused while entities use it."""
    with ctx.module.read_connection() as conn:
        used = conn.execute(select(func.count()).select_from(tree).where(tree.c.type == etype.name)).scalar_one()
    if used:
        raise CommandRejected(f"entity type {etype.name!r} is used by {used} entities")
    if not etype.removed:
        etype._remove()


def _check_status(ctx: CommandCtx, entity_type: str, at: str | None, status: str) -> None:
    """The modules' status checks (``entities.status_checks``, V3-D75), each with its own
    module's context; ``at``: the entity, or its parent when it is being created."""
    commands = ctx.module.org.commands
    for found in ctx.module.contributions("status_checks"):
        found.check(commands.module_context(found.namespace), entity_type, at, status)


def _parent_on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    """Creating is checked on the parent entity (``org:self`` at the top level)."""
    return entity_object(payload.parent_id) if payload.parent_id else "org:self"


@module.command(contract.create_entity, aggregate=Entity, permission=PERM_WRITE, on=_parent_on)
def create_entity(ctx: CommandCtx, payload: CreateEntity) -> Entity:
    """Create an entity under ``parent_id`` (None: the org)."""
    _check_parent(ctx, payload.type, payload.parent_id)
    _check_code(ctx, payload.type, payload.code)
    _check_attributes(ctx, payload.type, payload.attributes)
    _check_status(ctx, payload.type, payload.parent_id, payload.status)
    return Entity(
        type=payload.type,
        code=payload.code,
        name=payload.name or payload.code,
        parent_id=payload.parent_id,
        attributes=payload.attributes,
        status=payload.status,
    )


@module.command(contract.rename_entity, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def rename_entity(ctx: CommandCtx, entity: Entity, payload: RenameEntity) -> None:
    _check_code(ctx, entity.type, payload.code)
    entity._rename(code=payload.code, name=payload.name or payload.code)


@module.command(contract.move_entity, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def move_entity(ctx: CommandCtx, entity: Entity, payload: MoveEntity) -> None:
    """Re-parent; refused when the type is not allowed there or it would make a cycle."""
    if payload.parent_id == entity.parent_id:
        return
    # Walk up from the new parent through the aggregates: meeting the entity is a cycle.
    seen: set[str] = set()
    cursor = payload.parent_id
    while cursor is not None and cursor not in seen:
        if cursor == entity.id:
            raise CommandRejected("an entity cannot move under itself or its descendants")
        seen.add(cursor)
        cursor = _entity(ctx, cursor).parent_id
    _check_parent(ctx, entity.type, payload.parent_id)
    entity._move(parent_id=payload.parent_id, old_parent_id=entity.parent_id)


@module.command(contract.change_attributes, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def change_attributes(ctx: CommandCtx, entity: Entity, payload: ChangeAttributes) -> None:
    _check_attributes(ctx, entity.type, payload.attributes)
    if payload.attributes != entity.attributes:
        entity._set_attributes(attributes=payload.attributes)


@module.command(contract.change_status, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def change_status(ctx: CommandCtx, entity: Entity, payload: ChangeStatus) -> None:
    _check_status(ctx, entity.type, entity.id, payload.status)
    entity._set_status(status=payload.status)


@module.command(contract.archive_entity, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def archive_entity(ctx: CommandCtx, entity: Entity, payload: NoPayload) -> None:
    if not entity.archived:
        entity._archive()


@module.command(contract.restore_entity, aggregate=Entity, permission=PERM_WRITE, on=entity_on)
def restore_entity(ctx: CommandCtx, entity: Entity, payload: NoPayload) -> None:
    if entity.archived:
        entity._restore()


# -- queries ----------------------------------------------------------------------------


def _rows(ctx: QueryCtx, stmt) -> list[EntityRow]:
    return [EntityRow.model_validate(dict(r._mapping)) for r in ctx.conn.execute(stmt)]


def _visible(ctx: QueryCtx, stmt):
    """Only the entities the caller may read (the access closure; see ``QueryCtx.visible``)."""
    return stmt.where(ctx.visible(tree.c.id, PERM_READ))


_cols = [
    tree.c.id,
    tree.c.type,
    tree.c.code,
    tree.c.name,
    tree.c.parent_id,
    tree.c.path,
    tree.c.depth,
    tree.c.status,
    tree.c.archived,
    tree.c.attributes,
]


@module.query(contract.entity_types, permission=PERM_READ)
def types_query(ctx: QueryCtx, params: NoPayload) -> list[EntityTypeRow]:
    rows = ctx.conn.execute(select(entity_types_table).order_by(entity_types_table.c.name)).all()
    return [EntityTypeRow.model_validate(dict(r._mapping)) for r in rows]


@module.query(contract.children, permission=PERM_READ)
def children_query(ctx: QueryCtx, params: ChildrenParams) -> list[EntityRow]:
    """The children of an entity (or the top level)."""
    stmt = select(*_cols).where(
        tree.c.parent_id.is_(None) if params.parent_id is None else tree.c.parent_id == params.parent_id
    )
    if params.type:
        stmt = stmt.where(tree.c.type == params.type)
    if not params.include_archived:
        stmt = stmt.where(tree.c.archived.is_(False))
    return _rows(ctx, _visible(ctx, stmt.order_by(tree.c.code)))


@module.query(contract.get_entity, permission=PERM_READ)
def get_query(ctx: QueryCtx, params: GetEntityParams) -> EntityRow:
    rows = _rows(ctx, _visible(ctx, select(*_cols).where(tree.c.id == params.id)))
    if not rows:
        raise AggregateNotFound(f"no entity {params.id}")
    return rows[0]


# -- filtering (V3-D66: entities.search and entity views) ----------------------------------

CANDIDATES_LIMIT = 50_000  # entities read to filter in Python (attributes, the tree's order)
_ABSENT = object()


def _candidates(flt: EntityFilter, under: str | None, *, include_archived: bool) -> Any:
    """What SQL narrows: types, status, text, below ``under`` (``flt.depth`` levels at most)."""
    stmt = select(*_cols)
    wanted = sorted(flt.wanted_types)
    if wanted:
        stmt = stmt.where(tree.c.type.in_(wanted))
    if flt.status is not None:
        stmt = stmt.where(tree.c.status == flt.status)
    if flt.text is not None:
        pieces = flt.path_pieces()
        if not pieces:
            stmt = stmt.where(false())  # only slashes: nothing to match
        else:
            *above, last = pieces
            stmt = stmt.where(_names_like(tree, last))
            for piece in above:  # a path: each piece matches one of the entity's ancestors
                up = tree.alias()
                stmt = stmt.where(
                    exists(
                        select(literal(1))
                        .select_from(ancestors.join(up, up.c.id == ancestors.c.ancestor_id))
                        .where(ancestors.c.descendant_id == tree.c.id, ancestors.c.depth > 0, _names_like(up, piece))
                    )
                )
    if under is not None:
        below = select(ancestors.c.descendant_id).where(ancestors.c.ancestor_id == under, ancestors.c.depth > 0)
        if flt.depth is not None:
            below = below.where(ancestors.c.depth <= flt.depth)
        stmt = stmt.where(tree.c.id.in_(below))
    elif flt.depth is not None:
        stmt = stmt.where(tree.c.depth <= flt.depth - 1)  # top-level entities are at depth 0
    if not include_archived:
        stmt = stmt.where(tree.c.archived.is_(False))
    return stmt


def _names_like(table: Any, piece: str) -> Any:
    """The code or the name contains ``piece`` (lowercase), without case; ``%`` and ``_`` are
    plain characters."""
    like = "%" + piece.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return or_(func.lower(table.c.code).like(like, escape="\\"), func.lower(table.c.name).like(like, escape="\\"))


def _sort_value(value: Any) -> tuple[int, Any]:
    """Absent values last; numbers before texts, so mixed values still sort."""
    if value is _ABSENT or value is None:
        return (3, "")
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, str):
        return (1, value.lower())
    return (2, str(value))


def order_rows(
    conn: Any,
    rows: list[EntityRow],
    order_by: list[str],
    extra_keys: Mapping[str, Callable[[EntityRow], Any]] | None = None,
) -> list[EntityRow]:
    """``rows`` in ``order_by``'s order (see :class:`EntityFilter`); the id breaks ties.
    ``extra_keys``: other key names a caller sorts by (an entity view's ``collection``)."""
    extra = dict(extra_keys or {})
    codes: dict[str, str] = {}
    if any(k.lstrip("-") == "path" for k in order_by):
        ids = list({i for r in rows for i in r.path.strip("/").split("/") if i})
        for chunk in [ids[i : i + 1000] for i in range(0, len(ids), 1000)]:
            found = conn.execute(select(tree.c.id, tree.c.code).where(tree.c.id.in_(chunk)))
            codes.update({r.id: r.code for r in found})
    out = sorted(rows, key=lambda r: r.id)
    for key in reversed(order_by):
        reverse = key.startswith("-")
        name = key.lstrip("-")

        def value(r: EntityRow, name: str = name) -> Any:
            if name in extra:
                return extra[name](r)
            if name == "path":
                return tuple(codes.get(i, "").lower() for i in r.path.strip("/").split("/") if i)
            if name.startswith("attributes."):
                return _sort_value(contract.attribute_at(r.attributes, name.split(".", 1)[1]))
            return _sort_value(getattr(r, name))

        out.sort(key=value, reverse=reverse)
    return out


def matching(
    ctx: QueryCtx,
    flt: EntityFilter,
    *,
    under: str | None,
    include_archived: bool,
    readable_only: bool = True,
    default_order: list[str] | None = None,
    extra_keys: Mapping[str, Callable[[EntityRow], Any]] | None = None,
) -> list[EntityRow]:
    """Every entity passing ``flt`` below ``under`` (the whole org without it), in
    ``flt.order_by`` (else ``default_order``) order. ``readable_only=False`` keeps the
    entities the caller may not read (a caller counting what it cannot see; never show
    them). Raises :class:`CommandRejected` beyond :data:`CANDIDATES_LIMIT` entities."""
    stmt = _candidates(flt, under, include_archived=include_archived).limit(CANDIDATES_LIMIT + 1)
    if readable_only:
        stmt = _visible(ctx, stmt)
    rows = _rows(ctx, stmt)
    if len(rows) > CANDIDATES_LIMIT:
        raise CommandRejected(
            f"more than {CANDIDATES_LIMIT} entities to filter: narrow by type, status or text, or search lower in the tree"
        )
    rest = flt.model_copy(update={"text": None})  # the text, a path too, is SQL's (_candidates)
    rows = [r for r in rows if rest.matches(r)]
    order = flt.order_by or default_order
    return order_rows(ctx.conn, rows, order, extra_keys) if order else rows


@module.query(contract.search, permission=PERM_READ)
def search_query(ctx: QueryCtx, params: SearchParams) -> list[EntityRow]:
    """Entities passing the filter (:class:`EntityFilter`), below an entity when asked;
    without ``order_by`` shallowest first, then by code; a page at a time (``offset``,
    ``limit``). Archived entities are included."""
    if not params.attributes and not params.order_by:
        # Everything in SQL: the page too. The id last: rows with the same depth and code
        # keep their order from page to page.
        stmt = _candidates(params, params.under, include_archived=True)
        stmt = stmt.order_by(tree.c.depth, tree.c.code, tree.c.id).offset(params.offset).limit(params.limit)
        return _rows(ctx, _visible(ctx, stmt))
    rows = matching(ctx, params, under=params.under, include_archived=True, default_order=["depth", "code"])
    return rows[params.offset : params.offset + params.limit]


@module.query(contract.path, permission=PERM_READ)
def path_query(ctx: QueryCtx, params: PathParams) -> list[EntityRow]:
    """The entity's ancestors, root first, then the entity."""
    stmt = (
        select(*_cols)
        .select_from(tree.join(ancestors, and_(ancestors.c.ancestor_id == tree.c.id)))
        .where(ancestors.c.descendant_id == params.id)
        .order_by(ancestors.c.depth.desc())
    )
    return _rows(ctx, _visible(ctx, stmt))


def seed_template(org: Any, template: str) -> list[str]:
    """Define the template's types if the org has none yet. Returns the names defined."""
    from tgzr.orgs.org.auth import system_principal

    if template not in TEMPLATES:
        raise ValueError(f"unknown entity template {template!r} (known: {', '.join(TEMPLATES)})")
    # Read the log, not the projection: it may not have caught up yet.
    from tgzr.orgs.eventstore import EventFilter

    existing = org.store.read(after=0, limit=1, filter=EventFilter.of(stream_types=["entities.EntityType"]))
    defined: list[str] = []
    if existing:
        return defined
    who = system_principal("entities", ("entities:*",))
    for spec in TEMPLATES[template]:
        try:
            org.commands.execute(who, "entities.EntityType", "define", spec)
            defined.append(spec.name)
        except CommandRejected:
            pass
    return defined


__all__ = [
    "PERM_ADMIN",
    "PERM_READ",
    "PERM_WRITE",
    "TEMPLATES",
    "Entity",
    "EntityType",
    "ancestors",
    "entity_object",
    "entity_on",
    "module",
    "seed_template",
    "tree",
    "type_id",
]
