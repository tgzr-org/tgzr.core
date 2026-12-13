"""The org side of entity collections and entity views (V3-D66, entity-collections.md).

- ``entity_collections.EntityCollection``: ``create`` (with its first members and attributes),
  ``rename``, ``delete``, on the root entity (``entity_collections:write``).
- ``entity_collections.Level``: one stream per (collection, entity in the root's subtree);
  ``change`` applies operations in order and appends one event per run of one kind.
- ``entity_collections.EntityView``: ``create``, ``rename``, ``set_criteria``, ``set_columns``,
  ``set_group_by`` (the default grouping), ``delete``, on the root entity.
- **Types** are contributed to the extension point ``entity_collections.types`` as
  :class:`~.contract.EntityCollectionType` (``basic`` by this module).
- Every event's access object is an entity (the root, or the level's entity): readers need
  ``entity_collections:read`` there.

Refusals carry a stable ``reason`` (``contract.REASONS``).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.contract import NoParams, NoPayload
from tgzr.orgs.contract.builtins import settings as settings_contract
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR, EntityRow, attribute_at, has_attribute
from tgzr.orgs.contract.builtins.settings import FieldSource
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.org.auth import Forbidden, Principal
from tgzr.orgs.org.builtin.entities import matching, order_rows
from tgzr.orgs.org.builtin.entities import tree as entities_tree
from tgzr.orgs.org.levels import NotUnder, ancestors_of, chain, is_under, level_labels, level_name, validate_fields
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EdgeInfo,
    Module,
    ModuleContext,
    OrgAggregate,
    Projection,
    QueryCtx,
    event,
)

from . import contract
from ._version import __version__
from .contract import (
    MAX_MEMBERS,
    MAX_VIEW_RESULTS,
    PERM_READ,
    PERM_WRITE,
    AttributeColumn,
    Cell,
    ChangeLevel,
    CollectionColumn,
    CollectionContents,
    ContentsParams,
    CreateEntityCollection,
    CreateEntityView,
    EntityCollectionType,
    EntityColumn,
    EntityViewCriteria,
    IgnoredItem,
    LevelChange,
    LevelHistoryParams,
    LevelRow,
    LevelsParams,
    ListedRow,
    ListParams,
    MemberRow,
    RenameEntityCollection,
    RenameEntityView,
    SettingsColumn,
    SetViewColumns,
    SetViewCriteria,
    SetViewGroupBy,
    TypeRow,
    ViewColumn,
    ViewContents,
    ViewContentsParams,
    ViewTable,
    ViewTableParams,
    ViewTableRow,
)
from .fold import Folded, Level, MemberOrder, fold_collection

__all__ = ["module"]

STATE_PROJECTION = "entity_collections.state"
NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.entity_collections"
_NS = uuid.UUID("5d1f3c62-8a7e-4f0b-9b8e-2c4d6a1e7f30")
_TypeLike = EntityCollectionType[Any, Any]


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets the Entity Collections app, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{APP}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2.3,<3",
    description="Entity collections (ordered, typed lists of entities cascading down the tree) and entity views (V3-D66)",
    migrations=Path(__file__).parent / "migrations",
    permissions={
        PERM_READ: {"entity": "viewer", "org": "member"},
        PERM_WRITE: {"entity": "editor"},
    },
    extension_points={"types": EntityCollectionType},
    contributes={"entity_collections.types": [contract.basic]},
    edge_requirements=edge_requirements,
)


def level_stream_id(collection_id: str, entity_id: str) -> str:
    return str(uuid.uuid5(_NS, f"level|{collection_id}|{entity_id}"))


def _entity(entity_id: str) -> str:
    return f"entity:{entity_id}"


def _rejected(message: str, reason: str) -> CommandRejected:
    return CommandRejected(message, reason=reason)


# -- types ------------------------------------------------------------------------------------


def installed_types(ctx: ModuleContext) -> dict[str, _TypeLike]:
    """The installed types by name; two modules giving one name are an error naming it."""
    found: dict[str, _TypeLike] = {}
    for t in ctx.contributions("types"):
        if t.name in found and found[t.name] is not t:
            raise _rejected(
                f"two installed modules provide the collection type {t.name!r}: uninstall one", "name_taken"
            )
        found[t.name] = t
    return found


def installed_type(ctx: ModuleContext, name: str, *, reason: str = "unknown_collection_type") -> _TypeLike:
    found = installed_types(ctx)
    t = found.get(name)
    if t is None:
        known = ", ".join(sorted(found)) or "none"
        module_ns = name.split(".", 1)[0]
        raise _rejected(
            f"no collection type {name!r} is installed (installed: {known}): install the org module "
            f"providing it (namespace {module_ns!r})",
            reason,
        )
    return t


# -- aggregates ---------------------------------------------------------------------------------


class EntityCollection(OrgAggregate):
    TOPIC = "entity_collections.EntityCollection"

    Created = contract.EntityCollectionCreated  # pyright: ignore[reportAssignmentType] - our event replaces the base default
    Renamed = contract.EntityCollectionRenamed
    Deleted = contract.EntityCollectionDeleted

    @event(Created)
    def __init__(
        self,
        type: str,  # noqa: A002
        root_id: str,
        name: str,
        description: str = "",
        attributes: dict[str, Any] | None = None,
        members: list[str] | None = None,
    ) -> None:
        self.type, self.root_id, self.name, self.description = type, root_id, name, description
        self.deleted = False

    def access_object(self) -> str:
        return _entity(self.root_id)

    @event(Renamed)
    def _rename(self, type: str, root_id: str, name: str, description: str = "") -> None:  # noqa: A002
        self.name, self.description = name, description

    @event(Deleted)
    def _delete(self, type: str, root_id: str, name: str) -> None:  # noqa: A002
        self.deleted = True


class LevelAggregate(OrgAggregate):
    """One level of one collection: what an entity changes for itself and its subtree."""

    TOPIC = "entity_collections.Level"

    AttributesSet = contract.AttributesSet
    AttributesUnset = contract.AttributesUnset
    MembersAdded = contract.MembersAdded
    MembersRemoved = contract.MembersRemoved
    MembersMoved = contract.MembersMoved
    MemberAttributesSet = contract.MemberAttributesSet
    MemberAttributesUnset = contract.MemberAttributesUnset

    collection_id: str = ""
    entity_id: str = ""

    def access_object(self) -> str:
        return _entity(self.entity_id)

    def _at(self, collection_id: str, entity_id: str) -> None:
        self.collection_id, self.entity_id = collection_id, entity_id

    @event(AttributesSet)
    def _attributes_set(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, values: dict[str, Any]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(AttributesUnset)
    def _attributes_unset(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, fields: list[str]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(MembersAdded)
    def _members_added(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, members: list[Any]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(MembersRemoved)
    def _members_removed(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, members: list[str]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(MembersMoved)
    def _members_moved(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, members: list[Any]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(MemberAttributesSet)
    def _member_attributes_set(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, members: list[Any]
    ) -> None:
        self._at(collection_id, entity_id)

    @event(MemberAttributesUnset)
    def _member_attributes_unset(
        self, collection_id: str, collection_type: str, root_id: str, entity_id: str, members: list[Any]
    ) -> None:
        self._at(collection_id, entity_id)


class EntityView(OrgAggregate):
    TOPIC = "entity_collections.EntityView"

    Created = contract.EntityViewCreated  # pyright: ignore[reportAssignmentType] - our event replaces the base default
    Renamed = contract.EntityViewRenamed
    CriteriaChanged = contract.EntityViewCriteriaChanged
    ColumnsChanged = contract.EntityViewColumnsChanged
    GroupByChanged = contract.EntityViewGroupByChanged
    Deleted = contract.EntityViewDeleted

    @event(Created)
    def __init__(
        self,
        root_id: str,
        name: str,
        criteria: dict[str, Any],
        description: str = "",
        columns: list[dict[str, Any]] | None = None,
        group_by: list[dict[str, Any]] | None = None,
    ) -> None:
        self.root_id, self.name, self.description = root_id, name, description
        self.deleted = False

    def access_object(self) -> str:
        return _entity(self.root_id)

    @event(Renamed)
    def _rename(self, root_id: str, name: str, description: str = "") -> None:
        self.name, self.description = name, description

    @event(CriteriaChanged)
    def _criteria(self, root_id: str, criteria: dict[str, Any]) -> None:
        pass

    @event(ColumnsChanged)
    def _columns(self, root_id: str, columns: list[dict[str, Any]]) -> None:
        pass

    @event(GroupByChanged)
    def _group_by(self, root_id: str, group_by: list[dict[str, Any]]) -> None:
        pass

    @event(Deleted)
    def _delete(self, root_id: str, name: str) -> None:
        self.deleted = True


module.aggregate(EntityCollection, read_permission=PERM_READ)
module.aggregate(LevelAggregate, read_permission=PERM_READ)
module.aggregate(EntityView, read_permission=PERM_READ)


# -- projection ------------------------------------------------------------------------------------

metadata = MetaData()
collections_table = Table(
    "entity_collections_collections",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("type", String(100), nullable=False),
    Column("root_id", String(36), nullable=False, index=True),
    Column("name", String(200), nullable=False),
    Column("description", String(2000), nullable=False),
    Column("attributes", JSON, nullable=False),  # given at creation: the root's first values
    Column("members", JSON, nullable=False),  # given at creation: the root's first members
    Column("version", Integer, nullable=False),
)
levels_table = Table(
    "entity_collections_levels",
    metadata,
    Column("collection_id", String(36), primary_key=True),
    Column("entity_id", String(36), primary_key=True),
    Column("operations", JSON, nullable=False),  # member operations, in order
    Column("attributes", JSON, nullable=False),  # fields set at this level
    Column("member_attributes", JSON, nullable=False),  # member id -> fields set at this level
    Column("changed_by", String, nullable=True),
    Column("changed_at", DateTime(timezone=True), nullable=True),
    Column("version", Integer, nullable=False),
)
member_index = Table(  # every (collection, level, entity) an add named: "containing" candidates
    "entity_collections_member_index",
    metadata,
    Column("collection_id", String(36), primary_key=True),
    Column("level_id", String(36), primary_key=True),
    Column("member_id", String(36), primary_key=True, index=True),
)
views_table = Table(
    "entity_collections_views",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("root_id", String(36), nullable=False, index=True),
    Column("name", String(200), nullable=False),
    Column("description", String(2000), nullable=False),
    Column("criteria", JSON, nullable=False),
    Column("columns", JSON, nullable=False),
    Column("group_by", JSON, nullable=False),
    Column("version", Integer, nullable=False),
)

_LEVEL_TOPICS = {
    contract.AttributesSet.TOPIC,
    contract.AttributesUnset.TOPIC,
    contract.MembersAdded.TOPIC,
    contract.MembersRemoved.TOPIC,
    contract.MembersMoved.TOPIC,
    contract.MemberAttributesSet.TOPIC,
    contract.MemberAttributesUnset.TOPIC,
}
_COLLECTION_TOPICS = {
    contract.EntityCollectionCreated.TOPIC,
    contract.EntityCollectionRenamed.TOPIC,
    contract.EntityCollectionDeleted.TOPIC,
}
_VIEW_TOPICS = {
    contract.EntityViewCreated.TOPIC,
    contract.EntityViewRenamed.TOPIC,
    contract.EntityViewCriteriaChanged.TOPIC,
    contract.EntityViewColumnsChanged.TOPIC,
    contract.EntityViewGroupByChanged.TOPIC,
    contract.EntityViewDeleted.TOPIC,
}


def _index(conn: Any, collection_id: str, level_id: str, member_id: str) -> None:
    m = member_index
    where = (m.c.collection_id == collection_id) & (m.c.level_id == level_id) & (m.c.member_id == member_id)
    if conn.execute(select(m.c.member_id).where(where)).first() is None:
        conn.execute(insert(m).values(collection_id=collection_id, level_id=level_id, member_id=member_id))


class StateProjection(Projection):
    name = STATE_PROJECTION
    metadata = metadata
    event_types = frozenset(_COLLECTION_TOPICS | _LEVEL_TOPICS | _VIEW_TOPICS)

    def handle(self, conn: Any, ev: Any) -> None:
        if ev.event_type in _COLLECTION_TOPICS:
            self._collection(conn, ev)
        elif ev.event_type in _VIEW_TOPICS:
            self._view(conn, ev)
        else:
            self._level(conn, ev)

    def _collection(self, conn: Any, ev: Any) -> None:
        t, d, cid = collections_table, ev.data, ev.aggregate_id
        if ev.event_type == contract.EntityCollectionCreated.TOPIC:
            conn.execute(
                insert(t).values(
                    id=cid,
                    type=d["type"],
                    root_id=d["root_id"],
                    name=d["name"],
                    description=d.get("description", ""),
                    attributes=d.get("attributes", {}),
                    members=d.get("members", []),
                    version=ev.aggregate_version,
                )
            )
            for m in d.get("members", []):
                _index(conn, cid, d["root_id"], m)
        elif ev.event_type == contract.EntityCollectionRenamed.TOPIC:
            conn.execute(
                update(t)
                .where(t.c.id == cid)
                .values(name=d["name"], description=d.get("description", ""), version=ev.aggregate_version)
            )
        else:
            conn.execute(delete(t).where(t.c.id == cid))
            conn.execute(delete(levels_table).where(levels_table.c.collection_id == cid))
            conn.execute(delete(member_index).where(member_index.c.collection_id == cid))

    def _view(self, conn: Any, ev: Any) -> None:
        t, d, vid = views_table, ev.data, ev.aggregate_id
        if ev.event_type == contract.EntityViewCreated.TOPIC:
            conn.execute(
                insert(t).values(
                    id=vid,
                    root_id=d["root_id"],
                    name=d["name"],
                    description=d.get("description", ""),
                    criteria=d["criteria"],
                    columns=d.get("columns", []),
                    group_by=d.get("group_by", []),
                    version=ev.aggregate_version,
                )
            )
            return
        if ev.event_type == contract.EntityViewDeleted.TOPIC:
            conn.execute(delete(t).where(t.c.id == vid))
            return
        values: dict[str, Any] = {"version": ev.aggregate_version}
        if ev.event_type == contract.EntityViewRenamed.TOPIC:
            values.update(name=d["name"], description=d.get("description", ""))
        elif ev.event_type == contract.EntityViewCriteriaChanged.TOPIC:
            values["criteria"] = d["criteria"]
        elif ev.event_type == contract.EntityViewGroupByChanged.TOPIC:
            values["group_by"] = d["group_by"]
        else:
            values["columns"] = d["columns"]
        conn.execute(update(t).where(t.c.id == vid).values(**values))

    def _level(self, conn: Any, ev: Any) -> None:
        t, d = levels_table, ev.data
        where = (t.c.collection_id == d["collection_id"]) & (t.c.entity_id == d["entity_id"])
        row = conn.execute(select(t).where(where)).first()
        operations = list(row.operations) if row is not None else []
        attributes = dict(row.attributes) if row is not None else {}
        member_attributes = {k: dict(v) for k, v in dict(row.member_attributes).items()} if row is not None else {}
        kind = ev.event_type
        if kind == contract.AttributesSet.TOPIC:
            attributes.update(d["values"])
        elif kind == contract.AttributesUnset.TOPIC:
            attributes = {k: v for k, v in attributes.items() if k not in d["fields"]}
        elif kind in (contract.MembersAdded.TOPIC, contract.MembersMoved.TOPIC):
            op = "add" if kind == contract.MembersAdded.TOPIC else "move"
            for m in d["members"]:
                operations.append({"op": op, "entity_id": m["entity_id"], "anchor": m.get("anchor", "last")})
                if op == "add":
                    _index(conn, d["collection_id"], d["entity_id"], m["entity_id"])
        elif kind == contract.MembersRemoved.TOPIC:
            operations += [{"op": "remove", "entity_id": m} for m in d["members"]]
        elif kind == contract.MemberAttributesSet.TOPIC:
            for m in d["members"]:
                member_attributes.setdefault(m["entity_id"], {}).update(m["values"])
        else:
            for m in d["members"]:
                kept = {k: v for k, v in member_attributes.get(m["entity_id"], {}).items() if k not in m["fields"]}
                if kept:
                    member_attributes[m["entity_id"]] = kept
                else:
                    member_attributes.pop(m["entity_id"], None)
        values = {
            "operations": operations,
            "attributes": attributes,
            "member_attributes": member_attributes,
            "changed_by": ev.actor,
            "changed_at": ev.occurred_at,
            "version": ev.aggregate_version,
        }
        if row is None:
            conn.execute(insert(t).values(collection_id=d["collection_id"], entity_id=d["entity_id"], **values))
        else:
            conn.execute(update(t).where(where).values(**values))


module.projection(StateProjection())


# -- reading the state ----------------------------------------------------------------------------


def _collection_row(conn: Any, collection_id: str) -> Any:
    row = conn.execute(select(collections_table).where(collections_table.c.id == collection_id)).first()
    if row is None:
        raise _rejected(f"no entity collection {collection_id}", "collection_not_found")
    return row


def _view_row(conn: Any, view_id: str) -> Any:
    row = conn.execute(select(views_table).where(views_table.c.id == view_id)).first()
    if row is None:
        raise _rejected(f"no entity view {view_id}", "view_not_found")
    return row


def _levels(conn: Any, collection: Any, entity_id: str) -> tuple[list[str], list[Level]]:
    """The chain from the collection's root down to ``entity_id``, and what each level holds
    (the collection's ``Created`` first, as the root's first changes)."""
    try:
        ids = chain(conn, entity_id, root=collection.root_id)
    except NotUnder:
        raise _rejected(
            f"{entity_id} is not {collection.root_id} or below it: a collection is seen from its root's subtree",
            "level_outside_root",
        ) from None
    t = levels_table
    rows = {
        r.entity_id: r
        for r in conn.execute(select(t).where(t.c.collection_id == collection.id, t.c.entity_id.in_(ids)))
    }
    out = [
        Level(
            collection.root_id,
            [{"op": "add", "entity_id": m, "anchor": "last"} for m in collection.members],
            dict(collection.attributes),
        )
    ]
    for lvl in ids:
        r = rows.get(lvl)
        if r is not None:
            out.append(Level(lvl, list(r.operations), dict(r.attributes), dict(r.member_attributes)))
    return ids, out


def _models(ctx: ModuleContext, type_name: str) -> tuple[_TypeLike | None, Any, Any]:
    t = installed_types(ctx).get(type_name)
    if t is None:
        return None, None, None
    return t, t.attributes_model, t.member_model


def fold_at(ctx: ModuleContext, conn: Any, collection: Any, entity_id: str) -> tuple[list[str], Folded]:
    ids, levels = _levels(conn, collection, entity_id)
    _, attributes_model, member_model = _models(ctx, collection.type)
    return ids, fold_collection(levels, attributes_model=attributes_model, member_model=member_model)


def _tree_rows(conn: Any, ids: Iterable[str]) -> dict[str, EntityRow]:
    t = entities_tree
    wanted = list(dict.fromkeys(ids))
    out: dict[str, EntityRow] = {}
    cols = [t.c.id, t.c.type, t.c.code, t.c.name, t.c.parent_id, t.c.path, t.c.depth, t.c.status, t.c.archived]
    for chunk in [wanted[i : i + 900] for i in range(0, len(wanted), 900)]:
        for r in conn.execute(select(*cols, t.c.attributes).where(t.c.id.in_(chunk))):
            out[r.id] = EntityRow.model_validate(dict(r._mapping))
    return out


_TOKEN = re.compile(r"[^\s()]+")


def _named(ctx: QueryCtx, ignored: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """The entities named in what was skipped, by their readable path (``PX / EP01 / SH010``)
    instead of their id; an entity gone, or that the caller may not read, keeps its id."""
    tokens = {t for _lvl, what, _why in ignored for t in _TOKEN.findall(what)}
    rows = _tree_rows(ctx.conn, tokens)
    readable = _readable(ctx, rows)
    paths = {i: p.replace("/", PATH_SEPARATOR) for i, p in _path_labels(ctx.conn, list(rows.values())).items()}
    paths = {i: p for i, p in paths.items() if i in readable}
    if not paths:
        return ignored
    return [(lvl, _TOKEN.sub(lambda m: paths.get(m.group(0), m.group(0)), what), why) for lvl, what, why in ignored]


def _readable(ctx: QueryCtx, ids: Iterable[str]) -> set[str]:
    t = entities_tree
    wanted = list(dict.fromkeys(ids))
    out: set[str] = set()
    for chunk in [wanted[i : i + 900] for i in range(0, len(wanted), 900)]:
        out |= set(
            ctx.conn.execute(select(t.c.id).where(t.c.id.in_(chunk), ctx.visible(t.c.id, "entities:read"))).scalars()
        )
    return out


def _require(ctx: QueryCtx, permission: str, entity_id: str) -> None:
    obj = _entity(entity_id)
    if not ctx.module.allows(ctx.principal, permission, obj):
        raise Forbidden(permission, obj)


def _under_root(row: EntityRow, root_id: str) -> bool:
    return f"/{root_id}/" in f"{row.path}/"


# -- commands ---------------------------------------------------------------------------------------


def _on_root(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    return _entity(payload.root_id)


def _on_level(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
    return _entity(payload.entity_id)


def _on_existing(table: Table) -> Callable[[Any, Any, str | None], str]:
    def on(ctx: Any, payload: Any, aggregate_id: str | None) -> str:
        with ctx.module.read_connection() as conn:
            row = conn.execute(select(table.c.root_id).where(table.c.id == aggregate_id)).first()
        return _entity(row.root_id) if row is not None else "org:self"

    return on


def _check_root(conn: Any, root_id: str) -> EntityRow:
    row = _tree_rows(conn, [root_id]).get(root_id)
    if row is None or row.archived:
        raise _rejected(f"no entity {root_id} (or it is archived)", "unknown_entity")
    return row


def _check_name(conn: Any, table: Table, root_id: str, name: str, *, other_than: str | None = None) -> None:
    for r in conn.execute(select(table.c.id, table.c.name).where(table.c.root_id == root_id)):
        if r.id != other_than and r.name.lower() == name.lower():
            what = "collection" if table is collections_table else "view"
            raise _rejected(
                f"a {what} named {r.name!r} is already bound to this entity: choose another name", "name_taken"
            )


def _check_member(rows: Mapping[str, EntityRow], entity_id: str, root_id: str, ctype: _TypeLike) -> None:
    row = rows.get(entity_id)
    if row is None or row.archived:
        raise _rejected(f"no entity {entity_id} (or it is archived)", "unknown_entity")
    if not _under_root(row, root_id):
        raise _rejected(
            f"{row.code} is not under the collection's root ({root_id}): members are in its subtree",
            "member_outside_root",
        )
    if not ctype.accepts_type(row.type):
        raise _rejected(
            f"a {ctype.title} collection does not accept {row.code} (a {row.type}); it accepts: {', '.join(ctype.accepts)}",
            "entity_type_not_accepted",
        )


def _live(agg: EntityCollection | EntityView) -> None:
    if agg.deleted:
        raise AggregateNotFound(str(agg.id))


@module.command(contract.create_collection, aggregate=EntityCollection, permission=PERM_WRITE, on=_on_root)
def create_collection(ctx: CommandCtx, payload: CreateEntityCollection) -> EntityCollection:
    """Create a collection of an installed type on a root entity, with its first members (in
    order) and attributes."""
    ctype = installed_type(ctx.module, payload.type)
    attributes = validate_fields(ctype.attributes_model, payload.attributes)
    if len(set(payload.members)) != len(payload.members):
        raise _rejected("a member is listed twice", "already_member")
    with ctx.module.read_connection() as conn:
        _check_root(conn, payload.root_id)
        _check_name(conn, collections_table, payload.root_id, payload.name)
        rows = _tree_rows(conn, payload.members)
    for m in payload.members:
        _check_member(rows, m, payload.root_id, ctype)
    return EntityCollection(
        type=ctype.name,
        root_id=payload.root_id,
        name=payload.name,
        description=payload.description,
        attributes=attributes,
        members=list(payload.members),
    )


@module.command(
    contract.rename_collection, aggregate=EntityCollection, permission=PERM_WRITE, on=_on_existing(collections_table)
)
def rename_collection(ctx: CommandCtx, agg: EntityCollection, payload: RenameEntityCollection) -> None:
    """Rename a collection (unique on its root, without case)."""
    _live(agg)
    with ctx.module.read_connection() as conn:
        _check_name(conn, collections_table, agg.root_id, payload.name, other_than=str(agg.id))
    if (payload.name, payload.description) != (agg.name, agg.description):
        agg._rename(type=agg.type, root_id=agg.root_id, name=payload.name, description=payload.description)


@module.command(
    contract.delete_collection, aggregate=EntityCollection, permission=PERM_WRITE, on=_on_existing(collections_table)
)
def delete_collection(ctx: CommandCtx, agg: EntityCollection, payload: NoPayload) -> None:
    """Delete a collection everywhere (its levels' events stay in the log)."""
    _live(agg)
    agg._delete(type=agg.type, root_id=agg.root_id, name=agg.name)


def _member_fields(model: Any, fields: Sequence[str]) -> None:
    unknown = sorted(set(fields) - set(model.model_fields))
    if unknown:
        raise _rejected(
            f"unknown field(s) {', '.join(unknown)} (known: {', '.join(model.model_fields)})", "unknown_field"
        )


def _anchor_of(op: Any) -> Any:
    a = op.anchor
    return a if isinstance(a, str) else a.model_dump()


@module.command(contract.change_level, aggregate=LevelAggregate, permission=PERM_WRITE, on=_on_level)
def change_level(ctx: CommandCtx, payload: ChangeLevel) -> LevelAggregate:
    """Change a collection at one level (an entity in its root's subtree): operations applied
    in order, all or none; one event per run of operations of one kind."""
    with ctx.module.read_connection() as conn:
        collection = _collection_row(conn, payload.collection_id)
        ctype = installed_type(ctx.module, collection.type, reason="type_not_installed")
        _, levels = _levels(conn, collection, payload.entity_id)
        folded = fold_collection(levels, attributes_model=ctype.attributes_model, member_model=ctype.member_model)
        added = [op.entity_id for op in payload.operations if op.op == "add"]
        rows = _tree_rows(conn, added)
    order = MemberOrder(folded.members)
    events: list[tuple[str, list[Any]]] = []  # (kind, items) runs

    def emit(kind: str, item: Any) -> None:
        if events and events[-1][0] == kind:
            events[-1][1].append(item)
        else:
            events.append((kind, [item]))

    for op in payload.operations:
        if op.op == "set_attributes":
            for name, value in validate_fields(ctype.attributes_model, op.values).items():
                emit("attributes_set", (name, value))
        elif op.op == "unset_attributes":
            _member_fields(ctype.attributes_model, op.fields)
            for name in op.fields:
                emit("attributes_unset", name)
        elif op.op in ("add", "move"):
            if op.op == "add":
                _check_member(rows, op.entity_id, collection.root_id, ctype)
            anchor = _anchor_of(op)
            skipped = order.apply({"op": op.op, "entity_id": op.entity_id, "anchor": anchor})
            if skipped is not None:
                reason, detail = skipped
                raise _rejected(
                    {
                        "already_member": f"{detail} is already a member",
                        "not_a_member": f"{detail} is not a member here",
                        "anchor_not_a_member": f"the anchor {detail} is not a member here",
                    }[reason],
                    reason,
                )
            emit("added" if op.op == "add" else "moved", {"entity_id": op.entity_id, "anchor": anchor})
        elif op.op == "remove":
            if order.apply({"op": "remove", "entity_id": op.entity_id}) is not None:
                raise _rejected(f"{op.entity_id} is not a member here", "not_a_member")
            emit("removed", op.entity_id)
        elif op.op == "set_member_attributes":
            if op.entity_id not in order:
                raise _rejected(f"{op.entity_id} is not a member here", "not_a_member")
            emit("member_set", (op.entity_id, validate_fields(ctype.member_model, op.values)))
        elif isinstance(op, contract.UnsetMemberAttributes):
            if op.entity_id not in order:
                raise _rejected(f"{op.entity_id} is not a member here", "not_a_member")
            _member_fields(ctype.member_model, op.fields)
            emit("member_unset", (op.entity_id, list(op.fields)))
    if len(order.members) > MAX_MEMBERS:
        raise _rejected(f"a collection holds at most {MAX_MEMBERS} members", "too_many_members")

    stream_id = level_stream_id(payload.collection_id, payload.entity_id)
    try:
        agg = ctx.load(LevelAggregate, stream_id)
    except AggregateNotFound:
        agg = LevelAggregate.blank(stream_id)
    ids = {
        "collection_id": payload.collection_id,
        "collection_type": collection.type,
        "root_id": collection.root_id,
        "entity_id": payload.entity_id,
    }
    for kind, items in events:
        if kind == "attributes_set":
            agg._attributes_set(**ids, values=dict(items))
        elif kind == "attributes_unset":
            agg._attributes_unset(**ids, fields=list(dict.fromkeys(items)))
        elif kind == "added":
            agg._members_added(**ids, members=items)
        elif kind == "moved":
            agg._members_moved(**ids, members=items)
        elif kind == "removed":
            agg._members_removed(**ids, members=items)
        elif kind == "member_set":
            agg._member_attributes_set(**ids, members=[{"entity_id": e, "values": v} for e, v in items])
        else:
            agg._member_attributes_unset(**ids, members=[{"entity_id": e, "fields": f} for e, f in items])
    return agg


def _check_sources(
    ctx: ModuleContext, conn: Any, root_id: str, collection_ids: Iterable[str]
) -> dict[str, tuple[Any, _TypeLike | None]]:
    """Each source collection exists and is visible wherever the view is (its root is the
    view's root or an ancestor)."""
    above = {root_id, *ancestors_of(conn, root_id)}
    out: dict[str, tuple[Any, _TypeLike | None]] = {}
    for cid in dict.fromkeys(collection_ids):
        row = _collection_row(conn, cid)
        if row.root_id not in above:
            raise _rejected(
                f"collection {row.name!r} is bound below or beside the view's root: a view reads collections "
                "bound to its root or above",
                "source_not_visible",
            )
        out[cid] = (row, installed_types(ctx).get(row.type))
    return out


def _check_criteria(ctx: ModuleContext, conn: Any, root_id: str, criteria: EntityViewCriteria) -> None:
    sources = _check_sources(ctx, conn, root_id, [s.collection_id for s in criteria.in_collections])
    for s in criteria.in_collections:
        _, ctype = sources[s.collection_id]
        if ctype is None:
            continue
        for model, filters in ((ctype.member_model, s.member_attributes), (ctype.attributes_model, s.attributes)):
            _member_fields(model, [f.path.split(".", 1)[0] for f in filters])


def _check_columns(ctx: CommandCtx, conn: Any, root_id: str, columns: Sequence[Any]) -> None:
    collection_columns = [c for c in columns if isinstance(c, CollectionColumn)]
    sources = _check_sources(ctx.module, conn, root_id, [c.collection_id for c in collection_columns])
    for c in collection_columns:
        _, ctype = sources[c.collection_id]
        if ctype is not None:
            _member_fields(ctype.member_model, [c.field])


def _dump_columns(columns: Sequence[Any]) -> list[dict[str, Any]]:
    return [c.model_dump(mode="json") for c in columns]


@module.command(contract.create_view, aggregate=EntityView, permission=PERM_WRITE, on=_on_root)
def create_view(ctx: CommandCtx, payload: CreateEntityView) -> EntityView:
    """Create a view on a root entity: criteria and columns."""
    with ctx.module.read_connection() as conn:
        _check_root(conn, payload.root_id)
        _check_name(conn, views_table, payload.root_id, payload.name)
        _check_criteria(ctx.module, conn, payload.root_id, payload.criteria)
        _check_columns(ctx, conn, payload.root_id, [*payload.columns, *payload.group_by])
    return EntityView(
        root_id=payload.root_id,
        name=payload.name,
        description=payload.description,
        criteria=payload.criteria.model_dump(mode="json", exclude_defaults=True),
        columns=_dump_columns(payload.columns),
        group_by=_dump_columns(payload.group_by),
    )


@module.command(contract.rename_view, aggregate=EntityView, permission=PERM_WRITE, on=_on_existing(views_table))
def rename_view(ctx: CommandCtx, agg: EntityView, payload: RenameEntityView) -> None:
    """Rename a view (unique on its root, without case)."""
    _live(agg)
    with ctx.module.read_connection() as conn:
        _check_name(conn, views_table, agg.root_id, payload.name, other_than=str(agg.id))
    if (payload.name, payload.description) != (agg.name, agg.description):
        agg._rename(root_id=agg.root_id, name=payload.name, description=payload.description)


@module.command(contract.set_view_criteria, aggregate=EntityView, permission=PERM_WRITE, on=_on_existing(views_table))
def set_view_criteria(ctx: CommandCtx, agg: EntityView, payload: SetViewCriteria) -> None:
    """Replace a view's criteria."""
    _live(agg)
    with ctx.module.read_connection() as conn:
        _check_criteria(ctx.module, conn, agg.root_id, payload.criteria)
    agg._criteria(root_id=agg.root_id, criteria=payload.criteria.model_dump(mode="json", exclude_defaults=True))


@module.command(contract.set_view_columns, aggregate=EntityView, permission=PERM_WRITE, on=_on_existing(views_table))
def set_view_columns(ctx: CommandCtx, agg: EntityView, payload: SetViewColumns) -> None:
    """Replace a view's columns."""
    _live(agg)
    with ctx.module.read_connection() as conn:
        _check_columns(ctx, conn, agg.root_id, payload.columns)
    agg._columns(root_id=agg.root_id, columns=_dump_columns(payload.columns))


@module.command(contract.set_view_group_by, aggregate=EntityView, permission=PERM_WRITE, on=_on_existing(views_table))
def set_view_group_by(ctx: CommandCtx, agg: EntityView, payload: SetViewGroupBy) -> None:
    """Replace a view's default grouping (columns' kinds, outermost first)."""
    _live(agg)
    with ctx.module.read_connection() as conn:
        _check_columns(ctx, conn, agg.root_id, payload.group_by)
    agg._group_by(root_id=agg.root_id, group_by=_dump_columns(payload.group_by))


@module.command(contract.delete_view, aggregate=EntityView, permission=PERM_WRITE, on=_on_existing(views_table))
def delete_view(ctx: CommandCtx, agg: EntityView, payload: NoPayload) -> None:
    """Delete a view."""
    _live(agg)
    agg._delete(root_id=agg.root_id, name=agg.name)


# -- queries -----------------------------------------------------------------------------------------


@module.query(contract.types, permission=PERM_READ)
def types_query(ctx: QueryCtx, params: NoParams) -> list[TypeRow]:
    """The installed collection types, with their models' JSON Schemas."""
    return [
        TypeRow(
            name=t.name,
            title=t.title,
            description=t.description,
            icon=t.icon,
            module=t.namespace,
            accepts=list(t.accepts),
            attributes_schema=t.attributes_model.model_json_schema(),
            member_schema=t.member_model.model_json_schema(),
        )
        for t in sorted(installed_types(ctx.module).values(), key=lambda t: t.title.lower())
    ]


def _source(level: str, labels: Mapping[str, str], readable: set[str]) -> FieldSource:
    return FieldSource(level=level if level in readable else None, label=level_name(level, labels))


class _Seen:
    """A collection seen from one entity, for one caller: the members they may read, the
    others counted, the skipped operations they may see."""

    def __init__(self, ctx: QueryCtx, collection: Any, entity_id: str) -> None:
        self.collection = collection
        self.entity_id = entity_id
        self.ids, self.folded = fold_at(ctx.module, ctx.conn, collection, entity_id)
        self.labels = level_labels(ctx, self.ids)
        self.readable_levels = set(self.labels)
        rows = _tree_rows(ctx.conn, self.folded.members)
        readable = _readable(ctx, self.folded.members)
        self.rows: dict[str, EntityRow] = {}
        self.hidden = 0
        self.ignored = [
            (lvl, what, why)
            for lvl, what, why in self.folded.ignored
            if not any(m in what for m in set(rows) - readable)
        ]
        for m in self.folded.members:
            row = rows.get(m)
            if row is None:
                self.ignored.append((collection.root_id, f"member {m}", "no such entity"))
            elif m not in readable:
                self.hidden += 1
            elif row.archived:
                self.ignored.append((collection.root_id, f"member {m}", "archived: hidden while it is"))
            elif not _under_root(row, collection.root_id):
                self.ignored.append(
                    (collection.root_id, f"member {m}", "moved out of the root's subtree: hidden while it is")
                )
            else:
                self.rows[m] = row
        self.ignored = _named(ctx, self.ignored)

    def source(self, level: str) -> FieldSource:
        return _source(level, self.labels, self.readable_levels)

    def contents(self, ctx: QueryCtx) -> CollectionContents:
        f, c = self.folded, self.collection
        return CollectionContents(
            id=c.id,
            type=c.type,
            type_installed=c.type in installed_types(ctx.module),
            name=c.name,
            description=c.description,
            root_id=c.root_id,
            entity_id=self.entity_id,
            attributes=f.attributes,
            attribute_sources={k: self.source(v) for k, v in f.attribute_sources.items()},
            members=[
                MemberRow(
                    entity=row,
                    attributes=f.member_attributes.get(m, {}),
                    sources={k: self.source(v) for k, v in f.member_sources.get(m, {}).items()},
                    added_by=self.source(f.added_by.get(m) or str(c.root_id)),
                )
                for m, row in self.rows.items()
            ],
            hidden=self.hidden,
            ignored=[
                IgnoredItem(
                    level=lvl if lvl in self.readable_levels else None,
                    label=level_name(lvl, self.labels),
                    what=what,
                    reason=why,
                )
                for lvl, what, why in self.ignored
            ],
        )


@module.query(contract.contents, permission=PERM_READ, projections=(STATE_PROJECTION,))
def contents_query(ctx: QueryCtx, params: ContentsParams) -> CollectionContents:
    """A collection seen from an entity (its root or below): attributes, members in order with
    their attributes, and where each value comes from."""
    _require(ctx, PERM_READ, params.entity_id)
    collection = _collection_row(ctx.conn, params.collection_id)
    return _Seen(ctx, collection, params.entity_id).contents(ctx)


def _actor_names(ctx: QueryCtx, actors: Sequence[str]) -> dict[str, str]:
    """Event actors (``<issuer>|<subject>``) that are members -> their display names."""
    members: dict[str, str] = {}
    for actor in set(actors):
        issuer, _, subject = actor.partition("|")  # an issuer is a URL: the first "|" ends it
        member = ctx.module.member_id(Principal(issuer=issuer, subject=subject, app=""))
        if member is not None:
            members[actor] = member
    names = ctx.module.member_names(members.values())
    return {actor: names[m] for actor, m in members.items() if m in names}


@module.query(contract.levels, permission=PERM_READ, projections=(STATE_PROJECTION,))
def levels_query(ctx: QueryCtx, params: LevelsParams) -> list[LevelRow]:
    """What each level holds, from the root down to the entity (for editors); the root's first
    level holds the collection's creation."""
    _require(ctx, PERM_READ, params.entity_id)
    collection = _collection_row(ctx.conn, params.collection_id)
    ids, _ = _levels(ctx.conn, collection, params.entity_id)
    labels = level_labels(ctx, ids)
    t = levels_table
    rows = {
        r.entity_id: r
        for r in ctx.conn.execute(select(t).where(t.c.collection_id == collection.id, t.c.entity_id.in_(ids)))
    }
    names = _actor_names(ctx, [r.changed_by for lvl, r in rows.items() if r.changed_by and lvl in labels])
    out: list[LevelRow] = []
    for lvl in ids:
        readable = lvl in labels
        r = rows.get(lvl)
        operations = list(r.operations) if r is not None else []
        attributes = dict(r.attributes) if r is not None else {}
        if lvl == collection.root_id:
            operations = [{"op": "add", "entity_id": m, "anchor": "last"} for m in collection.members] + operations
            attributes = {**dict(collection.attributes), **attributes}
        out.append(
            LevelRow(
                level=lvl if readable else None,
                label=level_name(lvl, labels),
                operations=operations,
                attributes=attributes,
                member_attributes=dict(r.member_attributes) if r is not None else {},
                changed_by=r.changed_by if r is not None and readable else None,
                changed_by_name=names.get(r.changed_by or "") if r is not None and readable else None,
                changed_at=r.changed_at if r is not None else None,
            )
        )
    return out


MAX_HISTORY = 1000  # changes read for one level, oldest first
_LEVEL_IDS = {"collection_id", "collection_type", "root_id", "entity_id"}


@module.query(contract.level_history, permission=PERM_READ)
def level_history_query(ctx: QueryCtx, params: LevelHistoryParams) -> list[LevelChange]:
    """Every change made at one level, oldest first, with who made it and when (read from the
    log: the level's stream; at the root, the collection's creation first)."""
    _require(ctx, PERM_READ, params.entity_id)
    collection = _collection_row(ctx.conn, params.collection_id)
    _levels(ctx.conn, collection, params.entity_id)  # the root or below it, else refused
    streams = [level_stream_id(collection.id, params.entity_id)]
    events = list(ctx.module.read_events(after=0, limit=MAX_HISTORY, filter=EventFilter.of(stream_ids=streams)))
    if params.entity_id == collection.root_id:
        created = ctx.module.read_events(
            after=0,
            limit=1,
            filter=EventFilter.of(event_types=[contract.EntityCollectionCreated.TOPIC], stream_ids=[collection.id]),
        )
        events = [*created, *events]
    names = _actor_names(ctx, [e.actor for e in events])
    out = []
    for e in events:
        if e.event_type == contract.EntityCollectionCreated.TOPIC:
            data = {"members": e.data.get("members", []), "attributes": e.data.get("attributes", {})}
        else:
            data = {k: v for k, v in e.data.items() if k not in _LEVEL_IDS}
        kind = e.event_type.rsplit(".", 1)[-1]
        out.append(LevelChange(at=e.occurred_at, by=e.actor, by_name=names.get(e.actor), kind=kind, data=data))
    return out


# -- views --------------------------------------------------------------------------------------------


class _Evaluated:
    """A view seen from one entity, for one caller."""

    def __init__(self, ctx: QueryCtx, view: Any, entity_id: str) -> None:
        if view.root_id != entity_id and not is_under(ctx.conn, entity_id, view.root_id):
            raise _rejected(
                f"{entity_id} is not {view.root_id} or below it: a view is seen from its root's subtree",
                "level_outside_root",
            )
        self.view = view
        self.entity_id = entity_id
        self.criteria = EntityViewCriteria.model_validate(view.criteria)
        self.problems: list[str] = []
        unordered = self.criteria.model_copy(update={"order_by": None})
        rows = matching(ctx, unordered, under=entity_id, include_archived=False, readable_only=False)
        order_in_first: dict[str, int] = {}
        for i, source in enumerate(self.criteria.in_collections):
            members = self._source_members(ctx, source)
            if members is None:
                rows = []
                break
            if i == 0:
                order_in_first = {m: n for n, m in enumerate(members)}
            rows = [r for r in rows if r.id in members]
        order = self.criteria.order_by or ["path", "code"]
        rows = order_rows(
            ctx.conn, rows, order, {"collection": lambda r: order_in_first.get(r.id, len(order_in_first))}
        )
        if len(rows) > MAX_VIEW_RESULTS:
            raise _rejected(
                f"the view gives {len(rows)} entities here, more than {MAX_VIEW_RESULTS}: narrow its criteria",
                "view_too_large",
            )
        readable = _readable(ctx, [r.id for r in rows])
        self.rows = [r for r in rows if r.id in readable]
        self.hidden = len(rows) - len(self.rows)

    def _source_members(self, ctx: QueryCtx, source: Any) -> list[str] | None:
        row = ctx.conn.execute(select(collections_table).where(collections_table.c.id == source.collection_id)).first()
        if row is None:
            self.problems.append(f"the source collection {source.collection_id} was deleted: nothing matches")
            return None
        try:
            _, folded = fold_at(ctx.module, ctx.conn, row, self.entity_id)
        except CommandRejected:
            self.problems.append(f"the source collection {row.name!r} is not seen from here: nothing matches")
            return None
        if not all(f.matches(folded.attributes) for f in source.attributes):
            return []
        return [
            m
            for m in folded.members
            if all(f.matches(folded.member_attributes.get(m, {})) for f in source.member_attributes)
        ]

    def contents(self, ctx: QueryCtx) -> ViewContents:
        v = self.view
        return ViewContents(
            id=v.id,
            name=v.name,
            description=v.description,
            root_id=v.root_id,
            entity_id=self.entity_id,
            criteria=self.criteria,
            columns=list(v.columns),
            group_by=list(v.group_by),
            entities=self.rows,
            hidden=self.hidden,
            problems=self.problems,
        )


@module.query(contract.view_contents, permission=PERM_READ, projections=(STATE_PROJECTION,))
def view_contents_query(ctx: QueryCtx, params: ViewContentsParams) -> ViewContents:
    """A view seen from an entity (its root or below): the entities below that entity passing
    its criteria, in order."""
    _require(ctx, PERM_READ, params.entity_id)
    return _Evaluated(ctx, _view_row(ctx.conn, params.view_id), params.entity_id).contents(ctx)


def _allowed(ctx: QueryCtx, permission: str, entity_ids: Iterable[str]) -> set[str]:
    return {e for e in entity_ids if ctx.module.allows(ctx.principal, permission, _entity(e))}


def _path_labels(conn: Any, rows: Sequence[EntityRow]) -> dict[str, str]:
    """Each row's readable path: the codes from the org's top level, ``"/"`` between."""
    ids = list({i for r in rows for i in r.path.strip("/").split("/") if i})
    codes: dict[str, str] = {}
    for n in range(0, len(ids), 500):
        found = conn.execute(
            select(entities_tree.c.id, entities_tree.c.code).where(entities_tree.c.id.in_(ids[n : n + 500]))
        )
        codes.update({r.id: r.code for r in found})
    return {r.id: "/".join(codes.get(i, i) for i in r.path.strip("/").split("/") if i) for r in rows}


class _Cells:
    """The cells of a view's columns for its rows (the table's columns and its groups)."""

    def __init__(self, ctx: QueryCtx, entity_id: str, rows: list[EntityRow], problems: list[str]) -> None:
        self.ctx, self.entity_id, self.rows, self.problems = ctx, entity_id, rows, problems
        self.ids = [r.id for r in rows]
        self.entity_writable = _allowed(ctx, "entities:write", self.ids) if self.ids else set()
        self._keys: dict[str, Any] | None = None
        self._paths: dict[str, str] | None = None
        self._seen: dict[str, _Seen | None] = {}

    def of(self, columns: Sequence[ViewColumn]) -> dict[str, list[Cell]]:
        cells: dict[str, list[Cell]] = {i: [] for i in self.ids}
        for col in columns:
            for r, cell in zip(self.rows, self.column(col), strict=True):
                cells[r.id].append(cell)
        return cells

    def column(self, col: ViewColumn) -> list[Cell]:
        ctx, rows = self.ctx, self.rows
        if isinstance(col, EntityColumn):
            if col.field == "path":
                if self._paths is None:
                    self._paths = _path_labels(ctx.conn, rows)
                return [Cell(value=self._paths[r.id]) for r in rows]
            return [
                Cell(value=getattr(r, col.field), editable=col.field != "type" and r.id in self.entity_writable)
                for r in rows
            ]
        if isinstance(col, AttributeColumn):
            out = []
            for r in rows:
                present = has_attribute(r.attributes, col.path)
                found = attribute_at(r.attributes, col.path)
                out.append(
                    Cell(value=found if present else None, present=present, editable=r.id in self.entity_writable)
                )
            return out
        if isinstance(col, SettingsColumn):
            if self._keys is None:
                self._keys = {k.name: k for k in ctx.query(settings_contract.settings_keys)}
            key = self._keys.get(col.key)
            if key is None or not self.ids:
                if key is None:
                    self.problems.append(f"no settings key {col.key!r} is installed")
                return [Cell(present=False) for _ in rows]
            answers = {
                a.entity_id: a
                for a in ctx.query(settings_contract.effective_many, {"entity_ids": self.ids, "key": col.key})
            }
            writable = _allowed(ctx, key.write, self.ids)
            out = []
            for r in rows:
                a = answers.get(r.id)
                if a is None or col.field not in a.values:
                    out.append(Cell(present=False))
                else:
                    out.append(
                        Cell(value=a.values[col.field], source=a.sources.get(col.field), editable=r.id in writable)
                    )
            return out
        assert isinstance(col, CollectionColumn)
        if col.collection_id not in self._seen:
            row = ctx.conn.execute(select(collections_table).where(collections_table.c.id == col.collection_id)).first()
            try:
                found_seen = _Seen(ctx, row, self.entity_id) if row is not None else None
            except CommandRejected:
                found_seen = None
            self._seen[col.collection_id] = found_seen
            if found_seen is None:
                self.problems.append(f"the collection {col.collection_id} of a column is not seen from here")
        seen = self._seen[col.collection_id]
        writable = (
            seen is not None
            and seen.collection.type in installed_types(ctx.module)
            and ctx.module.allows(ctx.principal, PERM_WRITE, _entity(self.entity_id))
        )
        ctype = installed_types(ctx.module).get(seen.collection.type) if seen is not None else None
        out = []
        for r in rows:
            if seen is None or r.id not in seen.rows:
                addable = (
                    writable
                    and seen is not None
                    and ctype is not None
                    and r.id not in seen.folded.members
                    and not r.archived
                    and ctype.accepts_type(r.type)
                )
                out.append(Cell(present=False, editable=False, addable=addable))
                continue
            values = seen.folded.member_attributes.get(r.id, {})
            source = seen.folded.member_sources.get(r.id, {}).get(col.field)
            out.append(
                Cell(
                    value=values.get(col.field),
                    present=col.field in values,
                    source=seen.source(source) if source is not None else None,
                    editable=writable,
                )
            )
        return out


def _group_key(cells: Sequence[Cell]) -> tuple[Any, ...]:
    """Rows sorted by their group values, outermost first: numbers, then text, empty last."""
    key: list[Any] = []
    for c in cells:
        v = c.value if c.present else None
        if v is None or v == "":
            key.append((2, 0, ""))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            key.append((0, v, ""))
        else:
            key.append((1, 0, str(v).lower()))
    return tuple(key)


@module.query(contract.view_table, permission=PERM_READ, projections=(STATE_PROJECTION,))
def view_table_query(ctx: QueryCtx, params: ViewTableParams) -> ViewTable:
    """A view's contents with its columns' values, their sources, and whether the caller may
    edit each cell (each column writes where its data lives); the columns ``params.columns``
    (else the view's own), grouped by ``params.group_by`` (else the view's own), the rows
    ordered by their group values."""
    _require(ctx, PERM_READ, params.entity_id)
    evaluated = _Evaluated(ctx, _view_row(ctx.conn, params.view_id), params.entity_id)
    contents = evaluated.contents(ctx)
    rows = contents.entities
    problems = list(contents.problems)
    found = _Cells(ctx, params.entity_id, rows, problems)
    shown = list(params.columns) if params.columns is not None else list(contents.columns)
    cells = found.of(shown)
    grouped_by = list(params.group_by) if params.group_by is not None else list(contents.group_by)
    groups = found.of(grouped_by)
    table_rows = [ViewTableRow(entity=r, cells=cells[r.id], groups=groups[r.id]) for r in rows]
    if grouped_by:
        table_rows.sort(key=lambda t: _group_key(t.groups))  # stable: the view's order within a group
    return ViewTable(
        **contents.model_dump(exclude={"problems", "entities", "columns", "group_by", "criteria"}),
        criteria=contents.criteria,
        columns=contents.columns,
        group_by=contents.group_by,
        shown_columns=shown,
        grouped_by=grouped_by,
        entities=rows,
        problems=problems,
        rows=table_rows,
    )


# -- listing ------------------------------------------------------------------------------------------


@module.query(contract.list_, permission=PERM_READ, projections=(STATE_PROJECTION,))
def list_query(ctx: QueryCtx, params: ListParams) -> list[ListedRow]:
    """The collections and views an entity sees (bound to it or above; with ``scope="subtree"``
    also below it), optionally only those holding ``containing``."""
    _require(ctx, PERM_READ, params.entity_id)
    conn = ctx.conn
    above = [*ancestors_of(conn, params.entity_id), params.entity_id]
    roots = set(above)
    if params.scope == "subtree":
        from tgzr.orgs.org.builtin.entities import ancestors as a

        below = conn.execute(
            select(a.c.descendant_id).where(a.c.ancestor_id == params.entity_id, a.c.depth > 0)
        ).scalars()
        roots |= _readable(ctx, below)
    types = installed_types(ctx.module)
    labels = level_labels(ctx, list(roots))
    out: list[ListedRow] = []

    def seen_from(root_id: str) -> str:
        return params.entity_id if root_id in above else root_id

    if params.kind in (None, "collection"):
        t = collections_table
        stmt = select(t).where(t.c.root_id.in_(list(roots)))
        if params.type is not None:
            stmt = stmt.where(t.c.type == params.type)
        candidates = list(conn.execute(stmt))
        if params.containing is not None:
            m = member_index
            holding = set(conn.execute(select(m.c.collection_id).where(m.c.member_id == params.containing)).scalars())
            kept = []
            for c in candidates:
                if c.id not in holding:
                    continue
                seen = _Seen(ctx, c, seen_from(c.root_id))
                if params.containing in seen.rows:
                    kept.append(c)
            candidates = kept
        for c in candidates:
            ctype = types.get(c.type)
            out.append(
                ListedRow(
                    id=c.id,
                    kind="collection",
                    name=c.name,
                    description=c.description,
                    root_id=c.root_id,
                    root_code=labels.get(c.root_id, ""),
                    type=c.type,
                    type_title=ctype.title if ctype is not None else c.type,
                    type_installed=ctype is not None,
                )
            )
    if params.kind in (None, "view") and params.type is None:
        t = views_table
        views = list(conn.execute(select(t).where(t.c.root_id.in_(list(roots)))))
        if params.containing is not None:
            views = [
                v for v in views if params.containing in {r.id for r in _Evaluated(ctx, v, seen_from(v.root_id)).rows}
            ]
        out += [
            ListedRow(
                id=v.id,
                kind="view",
                name=v.name,
                description=v.description,
                root_id=v.root_id,
                root_code=labels.get(v.root_id, ""),
            )
            for v in views
        ]
    depth = {r: i for i, r in enumerate(above)}
    return sorted(out, key=lambda r: (r.kind, depth.get(r.root_id, len(depth)), r.name.lower()))
