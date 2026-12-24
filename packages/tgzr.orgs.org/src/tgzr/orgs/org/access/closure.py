"""The closure index (entities-and-access.md, "The closure index"; V3-D17).

Tables (one projection, ``access.closure``):

- ``access_tuples``: the current tuple set (from ``access.Tuple.Written`` /
  ``Deleted``). A userset subject is also split into ``us_type``, ``us_id``
  and ``us_relation``.
- ``access_closure(object_type, object_id, relation, subject_set)``: for every
  object, the subject sets holding each relation after expanding ``includes``
  and ``inherit_from: parent``. Groups are NOT expanded into users: a row holds
  ``group:compositors#member``, never each compositor. Indexed on
  ``(subject_set, relation, object_type, object_id)`` and (its primary key)
  ``(object_type, object_id, relation, subject_set)``. The spec's ``object``
  column is split into type and id so that :meth:`AccessIndex.visible` returns
  bare ids and stays an index range on every database.
- ``access_memberships(member, userset)``: who is in which userset, read from
  the closure: every userset of a non-tree object (``group:g#member``,
  ``org:self#admin``, ``org:self#member``), and the entity usersets that some
  tuple uses as its subject (``entity:e#editor``). Entity usersets nobody
  references are left out: they would be one row per closure row. A principal's subject sets are their own subjects plus the
  usersets reachable through these edges (group nesting included).
- ``access_bindings``: admin overrides of permission bindings (``access.Binding.*``).
- ``access_state``: the last position applied, which keys the subject-set cache.

Incremental maintenance:

- a tuple on an entity adds rows for the entity and its descendants (read from
  ``entities_ancestors``); deleting it recomputes only that subject's rows;
- ``entities.Entity.Created`` gives the new entity its own tuples' rows plus
  the rows inherited from its parent's closure rows;
- ``entities.Entity.Moved`` recomputes the moved subtree;
- a tuple on a group (or any non-tree object) touches that object's rows and
  the memberships of usersets on it, nothing else.

**Ordering:** tuple writes and moves read ``entities_ancestors``, so the
closure must see the tree at least as recent as the event it applies. Run
:class:`AccessClosure.apply` after the entities tree projection in the same
transaction (or the projection after it in the same follower). Every handler
recomputes from the current state, so a tree that is *ahead* is harmless.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    ColumnElement,
    CompoundSelect,
    Connection,
    Executable,
    Index,
    Integer,
    MetaData,
    Select,
    String,
    Table,
    and_,
    bindparam,
    delete,
    exists,
    false,
    insert,
    literal,
    or_,
    select,
    true,
    union,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from tgzr.orgs.contract import StoredEvent
from tgzr.orgs.contract.builtins.access import (
    BindingReset,
    BindingSet,
    Holder,
    TupleDeleted,
    TupleWritten,
)
from tgzr.orgs.contract.builtins.entities import EntityCreated, EntityMoved
from tgzr.orgs.contract.builtins.links import LINK_TUPLE_EVENTS, LINK_UNTUPLE_EVENTS
from tgzr.orgs.eventstore import EventFilter, Projection

from .model import BUILTIN_MODEL, AccessModelError, AuthorizationModel, Bindings
from .tuples import EVERY_MEMBER, ORG_SELF, ObjectRef, RelationTuple, make_tuple, parse_object, parse_tuple

__all__ = [
    "ACCESS_EVENT_TYPES",
    "CLOSURE_PROJECTION",
    "ENTITIES_ANCESTORS",
    "AccessClosure",
    "AccessClosureProjection",
    "AccessIndex",
    "Decision",
    "access_bindings",
    "access_closure",
    "access_md",
    "access_memberships",
    "access_state",
    "access_tuples",
    "create_access_tables",
    "principal_subjects",
]

CLOSURE_PROJECTION = "access.closure"
ACCESS_EVENT_TYPES = frozenset(
    {
        TupleWritten.TOPIC,
        TupleDeleted.TOPIC,
        BindingSet.TOPIC,
        BindingReset.TOPIC,
        EntityCreated.TOPIC,
        EntityMoved.TOPIC,
    }
    | LINK_TUPLE_EVENTS
    | LINK_UNTUPLE_EVENTS
)

_TYPE, _ID, _REL, _SUBJ = String(100), String(300), String(100), String(600)

access_md = MetaData()
access_tuples = Table(
    "access_tuples",
    access_md,
    Column("object_type", _TYPE, primary_key=True),
    Column("object_id", _ID, primary_key=True),
    Column("relation", _REL, primary_key=True),
    Column("subject", _SUBJ, primary_key=True),
    Column("us_type", _TYPE, nullable=True),
    Column("us_id", _ID, nullable=True),
    Column("us_relation", _REL, nullable=True),
    Index("ix_access_tuples_userset", "us_type", "us_id", "us_relation"),
    Index("ix_access_tuples_subject", "subject"),
)
access_closure = Table(
    "access_closure",
    access_md,
    Column("object_type", _TYPE, primary_key=True),
    Column("object_id", _ID, primary_key=True),
    Column("relation", _REL, primary_key=True),
    Column("subject_set", _SUBJ, primary_key=True),
    Index("ix_access_closure_subject", "subject_set", "relation", "object_type", "object_id"),
)
access_memberships = Table(
    "access_memberships",
    access_md,
    Column("member", _SUBJ, primary_key=True),
    Column("userset", _SUBJ, primary_key=True),
    Column("us_type", _TYPE, nullable=False),
    Column("us_id", _ID, nullable=False),
    Column("us_relation", _REL, nullable=False),
    Index("ix_access_memberships_object", "us_type", "us_id"),
    Index("ix_access_memberships_userset", "userset"),
)
access_bindings = Table(
    "access_bindings",
    access_md,
    Column("permission", String(200), primary_key=True),
    Column("bindings", JSON, nullable=False),
)
access_state = Table(
    "access_state",
    access_md,
    Column("key", String(50), primary_key=True),
    Column("value", BigInteger, nullable=False),
)

# The entities builtin's closure table (depth 0 = self). Only described here: the
# entities builtin owns and creates it; pass its Table to share the metadata.
_tree_md = MetaData()
ENTITIES_ANCESTORS = Table(
    "entities_ancestors",
    _tree_md,
    Column("ancestor_id", String(36), primary_key=True),
    Column("descendant_id", String(36), primary_key=True),
    Column("depth", Integer, nullable=False),
    Index("ix_entities_ancestors_descendant", "descendant_id", "depth"),
)

_POSITION = "position"

# Any select, whatever its columns (SQLAlchemy 2.1 types selects by their row).
AnySelect = Select[*tuple[Any, ...]]
AnyCompound = CompoundSelect[*tuple[Any, ...]]


def principal_subjects(
    *,
    issuer: str | None = None,
    subject: str | None = None,
    service_id: str | None = None,
    member: bool = False,
    link_id: str | None = None,
) -> list[str]:
    """A principal's own subjects: ``user:<iss>|<sub>`` for a person, ``service:<id>``
    for a service principal, ``org:link:<id>`` for a linked org acting as an org,
    ``*`` when the principal is an active member (``org:self#member@*`` is
    "every member")."""
    out: list[str] = []
    if issuer is not None and subject is not None:
        out.append(f"user:{issuer}|{subject}")
    if service_id is not None:
        out.append(f"service:{service_id}")
    if link_id is not None:
        out.append(f"org:link:{link_id}")
    if member:
        out.append(EVERY_MEMBER)
    return out


def _insert_ignore(dialect: str, table: Table, cols: Sequence[str], sel: AnySelect) -> Executable:
    if dialect == "postgresql":
        return pg_insert(table).from_select(list(cols), sel).on_conflict_do_nothing()
    return insert(table).from_select(list(cols), sel).prefix_with("OR IGNORE")


_CLOSURE_COLS = ("object_type", "object_id", "relation", "subject_set")
_MEMBER_COLS = ("member", "userset", "us_type", "us_id", "us_relation")


def _lit(value: str) -> ColumnElement[str]:
    return literal(value, String())


def _no_index(col: Any) -> ColumnElement[str]:
    """``col || ''``: keeps SQLite (no statistics) from driving a subtree query from
    the tuples, which enumerates the descendants of every granted entity. With
    it the plan starts from the subtree (240 ms -> 7 ms for 1,000 entities in a
    100,000-entity tree). Harmless on PostgreSQL."""
    return col + _lit("")


def _bp(name: str) -> ColumnElement[str]:
    return bindparam(name, type_=String())


class AccessClosure:
    """Applies access and entity events to the closure index tables.

    ``ancestors`` is the entities closure table (:data:`ENTITIES_ANCESTORS`
    or the entities builtin's own ``Table``). Every method takes the
    transaction's connection and never commits. Statements are built once per
    shape and cached (SQLAlchemy then only binds values).
    """

    def __init__(self, model: AuthorizationModel = BUILTIN_MODEL, ancestors: Table = ENTITIES_ANCESTORS) -> None:
        trees = model.tree_types()
        if len(trees) > 1:
            raise AccessModelError(f"the closure index supports one tree type (entity), the model has {trees}")
        self.model = model
        self.tree_type = trees[0] if trees else "entity"
        self.ancestors = ancestors
        self._stmts: dict[tuple[Any, ...], Executable] = {}

    # -- events --------------------------------------------------------------------------

    def apply(self, conn: Connection, ev: StoredEvent) -> None:
        """Apply one event (other event types are ignored) and record its position
        (``access_state``: it keys :class:`AccessIndex`'s subject-set cache)."""
        et, d = ev.event_type, ev.data
        if et not in ACCESS_EVENT_TYPES:
            return
        _set_position(conn, ev.position)
        if et == TupleWritten.TOPIC:
            self.write_tuple(conn, make_tuple(d["object"], d["relation"], d["subject"]))
        elif et == TupleDeleted.TOPIC:
            self.delete_tuple(conn, make_tuple(d["object"], d["relation"], d["subject"]))
        elif et == EntityCreated.TOPIC:
            self.entity_created(conn, ev.stream_id, d.get("parent_id"))
        elif et == EntityMoved.TOPIC:
            self.entity_moved(conn, ev.stream_id)
        elif et == BindingSet.TOPIC:
            self.set_binding(conn, d["permission"], d["bindings"])
        elif et == BindingReset.TOPIC:
            self.reset_binding(conn, d["permission"])
        elif et in LINK_TUPLE_EVENTS:
            # A link's grants (cross-org.md): tuples to the link principal, written in
            # the event's own transaction.
            for text in d.get("tuples") or ():
                self.write_tuple(conn, parse_tuple(text))
        elif et in LINK_UNTUPLE_EVENTS:
            for text in d.get("tuples") or ():
                self.delete_tuple(conn, parse_tuple(text))

    # -- helpers -------------------------------------------------------------------------

    def _stmt(self, conn: Connection, key: tuple[Any, ...], build: Callable[[str], Executable]) -> Executable:
        full = (conn.dialect.name, *key)
        stmt = self._stmts.get(full)
        if stmt is None:
            stmt = self._stmts[full] = build(conn.dialect.name)
        return stmt

    def _relations(self, type_name: str) -> list[str]:
        try:
            return self.model.relations_of(type_name)
        except AccessModelError:
            return []  # a type no longer in the model (module removed): tuples kept, no rows

    def _reach(self, type_name: str, relation: str) -> dict[str, int | None]:
        return self.model.reach(type_name, relation)

    def _pred(self, type_name: str, relation: str, rel_col: Any, depth_col: Any) -> ColumnElement[bool]:
        """SQL: a tuple with relation ``rel_col`` on an ancestor at ``depth_col`` gives ``relation``."""
        reach = self._reach(type_name, relation)
        anywhere = sorted(r for r, d in reach.items() if d is None)
        terms: list[ColumnElement[bool]] = []
        if anywhere:
            terms.append(rel_col.in_(anywhere))
        for r, d in sorted(reach.items()):
            if d is not None:
                terms.append(and_(rel_col == r, depth_col <= d))
        return or_(*terms) if terms else false()

    def _in_scope(self, type_col: Any, id_col: Any, tree: bool) -> ColumnElement[bool]:
        """SQL: (type_col, id_col) is the object (bind params stype, sid) or, for an
        entity, a descendant of it (the entity itself included)."""
        if tree:
            a = self.ancestors
            subtree = select(a.c.descendant_id).where(a.c.ancestor_id == _bp("sid"))
            return and_(type_col == self.tree_type, id_col.in_(subtree))
        return and_(type_col == _bp("stype"), id_col == _bp("sid"))

    def _userset_of(self, c: Any) -> ColumnElement[str]:
        """SQL: ``<type>:<id>#<relation>`` of a closure row."""
        return c.c.object_type + _lit(":") + c.c.object_id + _lit("#") + c.c.relation

    def _refresh_memberships(self, conn: Connection, scope: ObjectRef) -> None:
        """Recompute the memberships of usersets on ``scope``: every userset of a
        non-tree object (groups, ``org:self``...), and the usersets of entities in
        the subtree that some tuple uses as its subject."""
        tree = scope.type == self.tree_type
        m, t, c = access_memberships, access_tuples, access_closure

        def drop(_: str) -> Executable:
            return delete(m).where(self._in_scope(m.c.us_type, m.c.us_id, tree))

        def fill(dialect: str) -> Executable:
            if not tree:
                sel = select(c.c.subject_set, self._userset_of(c), c.c.object_type, c.c.object_id, c.c.relation).where(
                    c.c.object_type == _bp("stype"), c.c.object_id == _bp("sid")
                )
                return _insert_ignore(dialect, m, _MEMBER_COLS, sel)
            refs = (
                select(t.c.subject, t.c.us_type, t.c.us_id, t.c.us_relation)
                .where(t.c.us_type.is_not(None), self._in_scope(t.c.us_type, t.c.us_id, True))
                .distinct()
                .subquery()
            )
            sel = select(c.c.subject_set, refs.c.subject, refs.c.us_type, refs.c.us_id, refs.c.us_relation).join(
                refs,
                and_(
                    c.c.object_type == refs.c.us_type,
                    c.c.object_id == refs.c.us_id,
                    c.c.relation == refs.c.us_relation,
                ),
            )
            return _insert_ignore(dialect, m, _MEMBER_COLS, sel)

        params = {"sid": scope.id} if tree else {"stype": scope.type, "sid": scope.id}
        conn.execute(self._stmt(conn, ("m-drop", tree), drop), params)
        conn.execute(self._stmt(conn, ("m-fill", tree), fill), params)

    def _add_userset_memberships(self, conn: Connection, t: RelationTuple) -> None:
        """An entity userset newly used as a subject gets its memberships."""
        us, rel = t.subject.userset, t.subject.relation
        if us is None or rel is None or us.type != self.tree_type:
            return
        c = access_closure

        def build(dialect: str) -> Executable:
            sel = select(c.c.subject_set, _bp("userset"), _bp("ustype"), _bp("usid"), _bp("usrel")).where(
                c.c.object_type == _bp("ustype"), c.c.object_id == _bp("usid"), c.c.relation == _bp("usrel")
            )
            return _insert_ignore(dialect, access_memberships, _MEMBER_COLS, sel)

        params = {"userset": str(t.subject), "ustype": us.type, "usid": us.id, "usrel": rel}
        conn.execute(self._stmt(conn, ("m-add",), build), params)

    def _drop_unreferenced_userset(self, conn: Connection, t: RelationTuple) -> None:
        """An entity userset no longer used as a subject loses its memberships."""
        if t.subject.userset is None or t.subject.userset.type != self.tree_type:
            return
        subject = str(t.subject)
        still = conn.execute(select(access_tuples.c.subject).where(access_tuples.c.subject == subject).limit(1)).first()
        if still is None:
            conn.execute(delete(access_memberships).where(access_memberships.c.userset == subject))

    # -- tuples --------------------------------------------------------------------------

    def write_tuple(self, conn: Connection, t: RelationTuple) -> bool:
        """Add a tuple and its closure rows. False if it was already there."""
        tt, a = access_tuples, self.ancestors
        otype, tree = t.object.type, t.object.type == self.tree_type
        key = {"ot": otype, "oi": t.object.id, "rel": t.relation, "subj": str(t.subject)}

        def exists_q(_: str) -> Executable:
            return select(tt.c.relation).where(
                tt.c.object_type == _bp("ot"),
                tt.c.object_id == _bp("oi"),
                tt.c.relation == _bp("rel"),
                tt.c.subject == _bp("subj"),
            )

        if conn.execute(self._stmt(conn, ("t-exists",), exists_q), key).first() is not None:
            return False
        us = t.subject.userset
        conn.execute(
            insert(tt).values(
                object_type=otype,
                object_id=t.object.id,
                relation=t.relation,
                subject=str(t.subject),
                us_type=us.type if us else None,
                us_id=us.id if us else None,
                us_relation=t.subject.relation if us else None,
            )
        )
        for rel in self._relations(otype):
            reach = self._reach(otype, rel)
            if t.relation not in reach:
                continue
            max_depth = reach[t.relation]

            def build(dialect: str, rel: str = rel, max_depth: int | None = max_depth) -> Executable:
                if tree:
                    sel = select(_lit(otype), a.c.descendant_id, _lit(rel), _bp("subj")).where(
                        a.c.ancestor_id == _bp("oi")
                    )
                    if max_depth is not None:
                        sel = sel.where(a.c.depth <= max_depth)
                else:
                    sel = select(_bp("ot"), _bp("oi"), _lit(rel), _bp("subj"))
                return _insert_ignore(dialect, access_closure, _CLOSURE_COLS, sel)

            conn.execute(self._stmt(conn, ("t-write", otype, rel, max_depth, tree), build), key)
        self._refresh_memberships(conn, t.object)
        self._add_userset_memberships(conn, t)
        return True

    def delete_tuple(self, conn: Connection, t: RelationTuple) -> bool:
        """Remove a tuple and recompute the rows it may have given. False if absent."""
        tt, c, a = access_tuples, access_closure, self.ancestors
        subject = str(t.subject)
        res = conn.execute(
            delete(tt).where(
                tt.c.object_type == t.object.type,
                tt.c.object_id == t.object.id,
                tt.c.relation == t.relation,
                tt.c.subject == subject,
            )
        )
        if not res.rowcount:
            return False
        otype, tree = t.object.type, t.object.type == self.tree_type
        params = (
            {"sid": t.object.id, "subj": subject} if tree else {"stype": otype, "sid": t.object.id, "subj": subject}
        )
        for rel in self._relations(otype):
            if t.relation not in self._reach(otype, rel):
                continue

            def drop(_: str, rel: str = rel) -> Executable:
                return delete(c).where(
                    self._in_scope(c.c.object_type, c.c.object_id, tree),
                    c.c.relation == rel,
                    c.c.subject_set == _bp("subj"),
                )

            def fill(dialect: str, rel: str = rel) -> Executable:
                if tree:
                    scope = a.alias("scope")
                    sel = (
                        select(_lit(otype), a.c.descendant_id, _lit(rel), tt.c.subject)
                        .select_from(
                            a.join(
                                scope,
                                and_(scope.c.descendant_id == a.c.descendant_id, scope.c.ancestor_id == _bp("sid")),
                            ).join(tt, and_(tt.c.object_type == otype, tt.c.object_id == _no_index(a.c.ancestor_id)))
                        )
                        .where(tt.c.subject == _bp("subj"), self._pred(otype, rel, tt.c.relation, a.c.depth))
                    )
                else:
                    sel = select(_lit(otype), tt.c.object_id, _lit(rel), tt.c.subject).where(
                        tt.c.object_type == _bp("stype"),
                        tt.c.object_id == _bp("sid"),
                        tt.c.subject == _bp("subj"),
                        tt.c.relation.in_(sorted(self._reach(otype, rel))),
                    )
                return _insert_ignore(dialect, c, _CLOSURE_COLS, sel)

            conn.execute(self._stmt(conn, ("t-del-drop", otype, rel, tree), drop), params)
            conn.execute(self._stmt(conn, ("t-del-fill", otype, rel, tree), fill), params)
        self._refresh_memberships(conn, t.object)
        self._drop_unreferenced_userset(conn, t)
        return True

    # -- the tree ------------------------------------------------------------------------

    def entity_created(self, conn: Connection, entity_id: str, parent_id: str | None) -> None:
        """The new entity's rows: its own tuples (written before it existed) plus
        what it inherits from its parent's closure rows. Needs no ancestors."""
        c, tt = access_closure, access_tuples
        etype = self.tree_type

        def drop(_: str) -> Executable:
            return delete(c).where(c.c.object_type == etype, c.c.object_id == _bp("eid"))

        conn.execute(self._stmt(conn, ("e-drop",), drop), {"eid": entity_id})
        for rel in self._relations(etype):

            def own(dialect: str, rel: str = rel) -> Executable:
                sel = select(_lit(etype), _bp("eid"), _lit(rel), tt.c.subject).where(
                    tt.c.object_type == etype,
                    tt.c.object_id == _bp("eid"),
                    tt.c.relation.in_(sorted(self._reach(etype, rel))),
                )
                return _insert_ignore(dialect, c, _CLOSURE_COLS, sel)

            conn.execute(self._stmt(conn, ("e-own", rel), own), {"eid": entity_id})
            sources = sorted(self.model.inherited_sources(etype, rel))
            if parent_id is not None and sources:

                def inherited(dialect: str, rel: str = rel, sources: list[str] = sources) -> Executable:
                    sel = select(_lit(etype), _bp("eid"), _lit(rel), c.c.subject_set).where(
                        c.c.object_type == etype, c.c.object_id == _bp("pid"), c.c.relation.in_(sources)
                    )
                    return _insert_ignore(dialect, c, _CLOSURE_COLS, sel)

                conn.execute(self._stmt(conn, ("e-inherit", rel), inherited), {"eid": entity_id, "pid": parent_id})
        self._refresh_memberships(conn, ObjectRef(etype, entity_id))

    def entity_moved(self, conn: Connection, entity_id: str) -> None:
        """Recompute the moved subtree from the tuples on its (new) ancestors."""
        c = access_closure

        def drop(_: str) -> Executable:
            return delete(c).where(self._in_scope(c.c.object_type, c.c.object_id, True))

        conn.execute(self._stmt(conn, ("mv-drop",), drop), {"sid": entity_id})
        self._insert_full(conn, entity_id)
        self._refresh_memberships(conn, ObjectRef(self.tree_type, entity_id))

    def _insert_full(self, conn: Connection, root_id: str | None) -> None:
        """Insert every entity's rows from the tuples on its ancestors (the subtree
        of ``root_id``, or every entity)."""
        a, tt = self.ancestors, access_tuples
        etype = self.tree_type
        scoped = root_id is not None
        for rel in self._relations(etype):

            def build(dialect: str, rel: str = rel) -> Executable:
                anc = _no_index(a.c.ancestor_id) if scoped else a.c.ancestor_id
                j = a.join(tt, and_(tt.c.object_type == etype, tt.c.object_id == anc))
                if scoped:
                    scope = a.alias("scope")
                    j = j.join(
                        scope, and_(scope.c.descendant_id == a.c.descendant_id, scope.c.ancestor_id == _bp("sid"))
                    )
                sel = (
                    select(_lit(etype), a.c.descendant_id, _lit(rel), tt.c.subject)
                    .select_from(j)
                    .where(self._pred(etype, rel, tt.c.relation, a.c.depth))
                )
                return _insert_ignore(dialect, access_closure, _CLOSURE_COLS, sel)

            params = {"sid": root_id} if scoped else {}
            conn.execute(self._stmt(conn, ("full", rel, scoped), build), params)

    def recompute_all(self, conn: Connection) -> None:
        """Rebuild the closure and memberships from ``access_tuples`` and the tree
        (after a model change, for example a module adding relations)."""
        c, m, tt = access_closure, access_memberships, access_tuples
        dialect = conn.dialect.name
        conn.execute(delete(m))
        conn.execute(delete(c))
        self._insert_full(conn, None)
        for type_name in sorted(self.model.types):
            if type_name == self.tree_type:
                continue
            for rel in self._relations(type_name):
                sel = select(tt.c.object_type, tt.c.object_id, _lit(rel), tt.c.subject).where(
                    tt.c.object_type == type_name, tt.c.relation.in_(sorted(self._reach(type_name, rel)))
                )
                conn.execute(_insert_ignore(dialect, c, _CLOSURE_COLS, sel))
        everything = select(c.c.subject_set, self._userset_of(c), c.c.object_type, c.c.object_id, c.c.relation).where(
            c.c.object_type != self.tree_type
        )
        conn.execute(_insert_ignore(dialect, m, _MEMBER_COLS, everything))
        referenced = (
            select(c.c.subject_set, tt.c.subject, tt.c.us_type, tt.c.us_id, tt.c.us_relation)
            .join(
                tt,
                and_(c.c.object_type == tt.c.us_type, c.c.object_id == tt.c.us_id, c.c.relation == tt.c.us_relation),
            )
            .where(tt.c.us_type == self.tree_type)
        )
        conn.execute(_insert_ignore(dialect, m, _MEMBER_COLS, referenced))

    # -- bindings ------------------------------------------------------------------------

    def set_binding(self, conn: Connection, permission: str, bindings: Mapping[str, Sequence[str]]) -> None:
        b = access_bindings
        conn.execute(delete(b).where(b.c.permission == permission))
        conn.execute(insert(b).values(permission=permission, bindings={k: list(v) for k, v in bindings.items()}))

    def reset_binding(self, conn: Connection, permission: str) -> None:
        conn.execute(delete(access_bindings).where(access_bindings.c.permission == permission))


def _set_position(conn: Connection, position: int) -> None:
    s = access_state
    res = conn.execute(update(s).where(s.c.key == _POSITION).values(value=position))
    if not res.rowcount:
        conn.execute(insert(s).values(key=_POSITION, value=position))


class AccessClosureProjection(Projection):
    """The ``access.closure`` projection on the log follower. Register it after the
    entities tree projection (see the module docstring, "Ordering")."""

    name = CLOSURE_PROJECTION
    metadata = access_md

    def __init__(
        self,
        model: AuthorizationModel = BUILTIN_MODEL,
        *,
        ancestors: Table = ENTITIES_ANCESTORS,
        batch_size: int = 100,
    ) -> None:
        self.closure = AccessClosure(model, ancestors)
        self.filter = EventFilter.of(event_types=ACCESS_EVENT_TYPES)
        self.batch_size = batch_size

    def handle(self, tx: Connection, events: Sequence[StoredEvent]) -> None:
        for ev in events:
            self.closure.apply(tx, ev)

    def reset(self, conn: Connection) -> None:
        for table in reversed(access_md.sorted_tables):
            conn.execute(delete(table))


def create_access_tables(conn: Connection) -> None:
    """Create the access tables (tests and tools; the org creates projection tables itself)."""
    access_md.create_all(conn)


# -- reading -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Decision:
    """The answer of :meth:`AccessIndex.check`. ``reason`` is written for a person."""

    allowed: bool
    reason: str
    relation: str | None = None  # the relation that granted (``admin`` for the override)
    subject_set: str | None = None  # the principal's subject set holding it

    def __bool__(self) -> bool:
        return self.allowed


class AccessIndex:
    """Reads the closure index: subject sets, checks, row filters and holders.

    One instance per org process. ``subject_sets`` results are cached per
    principal for one projection position (``access_state``), so a request
    costs one small query once the cache is warm.
    """

    def __init__(
        self,
        model: AuthorizationModel = BUILTIN_MODEL,
        *,
        ancestors: Table = ENTITIES_ANCESTORS,
        cache_size: int = 4096,
    ) -> None:
        self.model = model
        self.ancestors = ancestors
        self.tree_type = (model.tree_types() or ["entity"])[0]
        # own subjects -> (position, subject sets, org admin or None until asked)
        self._cache: OrderedDict[frozenset[str], tuple[int, frozenset[str], bool | None]] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()
        # Hot paths: statements built once (SQLAlchemy then only binds values).
        c, m = access_closure, access_memberships
        self._visible: dict[tuple[str, str], AnySelect | AnyCompound] = {}
        self._q_position = select(access_state.c.value).where(access_state.c.key == _POSITION)
        self._q_members = select(m.c.userset).where(
            m.c.member.in_(bindparam("members", expanding=True, type_=String()))
        )
        admin = and_(c.c.object_type == "org", c.c.object_id == "self", c.c.relation == "admin")
        granted = and_(
            c.c.object_type == bindparam("otype"),
            c.c.object_id == bindparam("oid"),
            c.c.relation.in_(bindparam("rels", expanding=True, type_=String())),
        )
        # Org relations a binding names for the object's type (org:self#storage:manager).
        org_granted = and_(
            c.c.object_type == "org",
            c.c.object_id == "self",
            c.c.relation.in_(bindparam("orgrels", expanding=True, type_=String())),
        )
        sets_in = c.c.subject_set.in_(bindparam("sets", expanding=True, type_=String()))
        self._q_check = select(c.c.relation, c.c.subject_set).where(sets_in, or_(granted, admin)).limit(1)
        self._q_check_org = (
            select(c.c.relation, c.c.subject_set).where(sets_in, or_(granted, org_granted, admin)).limit(1)
        )
        self._q_admin = select(c.c.relation, c.c.subject_set).where(sets_in, admin).limit(1)

    def clear_cache(self) -> None:
        """Forget cached subject sets (after the access tables were emptied by hand)."""
        with self._lock:
            self._cache.clear()

    def position(self, conn: Connection) -> int:
        """The last log position the closure projection applied (0: none)."""
        row = conn.execute(self._q_position).first()
        return int(row[0]) if row else 0

    def bindings(
        self, conn: Connection, declared: Mapping[str, Mapping[str, str | Sequence[str]]] | None = None
    ) -> Bindings:
        """``declared`` (the modules' bindings) with the admin overrides stored in ``access_bindings``."""
        rows = conn.execute(select(access_bindings.c.permission, access_bindings.c.bindings)).all()
        return Bindings(declared, {r.permission: r.bindings for r in rows})

    def subject_sets(
        self, conn: Connection, principal_subjects: Iterable[str], position: int | None = None
    ) -> frozenset[str]:
        """The principal's own subjects plus every userset they are in, recursively
        (group nesting, entity usersets), from ``access_memberships``. Cached per
        ``position`` (default: :meth:`position`), which must move whenever the index does."""
        return self.principal_access(conn, principal_subjects, position, admin=False)[0]

    def principal_access(
        self,
        conn: Connection,
        principal_subjects: Iterable[str],
        position: int | None = None,
        *,
        admin: bool = True,
    ) -> tuple[frozenset[str], bool | None]:
        """``(subject sets, org admin)`` of a principal, both cached per ``position``
        (default: :meth:`position`). ``admin=False``: the admin flag is not computed
        (``None`` unless cached)."""
        own = frozenset(principal_subjects)
        pos = self.position(conn) if position is None else position
        with self._lock:
            hit = self._cache.get(own)
            if hit is not None and hit[0] == pos and (hit[2] is not None or not admin):
                self._cache.move_to_end(own)
                return hit[1], hit[2]
        if hit is not None and hit[0] == pos:
            result = hit[1]
        else:
            sets = set(own)
            frontier = set(own)
            while frontier:
                found = conn.execute(self._q_members, {"members": sorted(frontier)}).scalars().all()
                frontier = set(found) - sets
                sets |= frontier
            result = frozenset(sets)
        is_admin = self.is_admin(conn, result) if admin else None
        with self._lock:
            self._cache[own] = (pos, result, is_admin)
            self._cache.move_to_end(own)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return result, is_admin

    def check(
        self,
        conn: Connection,
        subjects: Iterable[str],
        permission: str,
        object: str,
        bindings: Bindings,
    ) -> Decision:
        """May the principal with ``subjects`` (see :func:`principal_subjects`) use
        ``permission`` on ``object``? One indexed query after the subject sets."""
        return self.check_sets(conn, self.subject_sets(conn, subjects), permission, object, bindings)

    def check_sets(
        self,
        conn: Connection,
        subject_sets: Iterable[str],
        permission: str,
        object: str,
        bindings: Bindings,
    ) -> Decision:
        """:meth:`check` with subject sets already expanded by :meth:`subject_sets`."""
        ref = parse_object(object)
        sets = sorted(subject_sets)
        rels = bindings.relations_for(permission, ref.type)
        org_rels = bindings.org_relations_for(permission, ref.type)
        row = None
        if sets and (rels or org_rels):
            params = {"sets": sets, "otype": ref.type, "oid": ref.id, "rels": list(rels)}
            if org_rels:
                row = conn.execute(self._q_check_org, {**params, "orgrels": list(org_rels)}).first()
            else:
                row = conn.execute(self._q_check, params).first()
        elif sets:
            row = conn.execute(self._q_admin, {"sets": sets}).first()
        if row is not None:
            relation, subject_set = str(row[0]), str(row[1])
            if relation == "admin" and not (str(ref) == ORG_SELF and "admin" in rels):
                reason = f"{permission} on {object}: {subject_set} is an org admin"
            elif relation in org_rels and relation not in rels:
                reason = f"{permission} on {object}: {subject_set} holds {relation} on {ORG_SELF}"
            else:
                reason = f"{permission} on {object}: {subject_set} holds {relation}"
            return Decision(True, reason, relation, subject_set)
        granting = [f"{', '.join(rels)} on {ref.type}"] if rels else []
        granting += [f"{', '.join(org_rels)} on {ORG_SELF}"] if org_rels else []
        if granting:
            reason = f"{permission} is needed on {object}: it is granted by {' or '.join(granting)}"
        else:
            reason = f"{permission} is needed on {object}: no relation grants it on {ref.type} objects"
        return Decision(False, reason)

    def is_admin(self, conn: Connection, subject_sets: Iterable[str]) -> bool:
        sets = sorted(subject_sets)
        if not sets:
            return False
        return conn.execute(self._q_admin, {"sets": sets}).first() is not None

    def visible(
        self,
        object_type: str,
        permission: str,
        subject_sets: Iterable[str],
        bindings: Bindings,
        *,
        admin: bool | None = None,
    ) -> AnySelect | AnyCompound:
        """A SQL selectable of the ids (without the ``<type>:`` prefix) of the
        ``object_type`` objects on which the subject sets hold ``permission``:
        use it as ``col.in_(index.visible(...))``.

        Org admins see every object (for entities: every row of
        ``entities_ancestors`` at depth 0). ``admin``: pass
        :meth:`is_admin` when the caller has a connection (the fast path):
        ``False`` gives only the granted ids, ``True`` every id (better: do not
        filter at all). ``None`` embeds the admin test in the SQL (a UNION,
        self-contained but slower on large sets). A holder of an org relation the
        binding names for the type (``org:self#storage:manager``) sees every object.
        """
        mode = "any" if admin is None else ("all" if admin else "granted")
        org_rels = list(bindings.org_relations_for(permission, object_type)) if mode != "all" else []
        key = (object_type, mode, bool(org_rels))
        stmt = self._visible.get(key)
        if stmt is None:
            stmt = self._visible[key] = self._build_visible(object_type, mode, bool(org_rels))
        params: dict[str, Any] = {
            "access_visible_sets": sorted(subject_sets),
            "access_visible_rels": list(bindings.relations_for(permission, object_type)),
        }
        if org_rels:
            params["access_visible_org_rels"] = org_rels
        return stmt.params(**params)

    def _build_visible(self, object_type: str, mode: str, org: bool = False) -> AnySelect | AnyCompound:
        c, a = access_closure, self.ancestors
        sets = bindparam("access_visible_sets", expanding=True, type_=String())
        rels = bindparam("access_visible_rels", expanding=True, type_=String())
        granted = select(c.c.object_id).where(
            c.c.object_type == object_type, c.c.relation.in_(rels), c.c.subject_set.in_(sets)
        )
        if mode == "granted" and not org:
            return granted
        if object_type == self.tree_type:
            everything = select(a.c.descendant_id).where(a.c.depth == 0)
        else:
            c2 = c.alias("every")
            everything = select(c2.c.object_id).where(c2.c.object_type == object_type).distinct()
        if mode == "all":
            return everything
        on_org = [c.c.relation == "admin"] if mode == "any" else []
        if org:
            on_org.append(c.c.relation.in_(bindparam("access_visible_org_rels", expanding=True, type_=String())))
        everyone = exists().where(
            c.c.object_type == "org", c.c.object_id == "self", or_(*on_org), c.c.subject_set.in_(sets)
        )
        return union(granted, everything.where(everyone))

    def visible_filter(
        self,
        col: ColumnElement[Any],
        object_type: str,
        permission: str,
        subject_sets: Iterable[str],
        bindings: Bindings,
        *,
        admin: bool | None = None,
    ) -> ColumnElement[bool]:
        """A WHERE clause: ``col`` (ids without the ``<type>:`` prefix) names an
        ``object_type`` object on which the subject sets hold ``permission``.

        A correlated EXISTS: one indexed probe per candidate row, so its cost
        follows the rows the query looks at, not the rows the principal can see.
        Prefer it to :meth:`visible` for narrow queries (children, search, a
        page); :meth:`visible` (an IN list) costs what the principal can see and
        suits listing everything. ``admin`` as in :meth:`visible`.
        """
        if admin:
            return true()
        c = access_closure.alias("access_visible")
        sets = sorted(subject_sets)
        rels = list(bindings.relations_for(permission, object_type))
        org_rels = list(bindings.org_relations_for(permission, object_type))
        granted = exists().where(
            c.c.object_type == object_type,
            c.c.object_id == col,
            c.c.relation.in_(rels),
            c.c.subject_set.in_(sets),
        )
        # On org:self: admin (unless the caller already knows it is not one), and the org
        # relations the binding names for the type (every object).
        on_org = [] if admin is False else ["admin"]
        on_org += org_rels
        if not on_org:
            return granted
        a = access_closure.alias("access_visible_admin")
        everyone = exists().where(
            a.c.object_type == "org", a.c.object_id == "self", a.c.relation.in_(on_org), a.c.subject_set.in_(sets)
        )
        return or_(everyone, granted)

    def who(self, conn: Connection, object: str) -> list[Holder]:
        """The tuples giving access to ``object``: direct ones and those on its
        ancestors (``inherited_from``), with what each gives on ``object``."""
        ref = parse_object(object)
        tt, a = access_tuples, self.ancestors
        holders: list[Holder] = []
        if ref.type == self.tree_type:
            rows = conn.execute(
                select(a.c.ancestor_id, a.c.depth, tt.c.relation, tt.c.subject)
                .select_from(a.join(tt, and_(tt.c.object_type == ref.type, tt.c.object_id == a.c.ancestor_id)))
                .where(a.c.descendant_id == ref.id)
                .order_by(a.c.depth, tt.c.relation, tt.c.subject)
            ).all()
            items = [(f"{ref.type}:{r.ancestor_id}", int(r.depth), r.relation, r.subject) for r in rows]
        else:
            rows = conn.execute(
                select(tt.c.relation, tt.c.subject)
                .where(tt.c.object_type == ref.type, tt.c.object_id == ref.id)
                .order_by(tt.c.relation, tt.c.subject)
            ).all()
            items = [(object, 0, r.relation, r.subject) for r in rows]
        for obj, depth, relation, subject in items:
            try:
                gives = self.model.granted_by(ref.type, relation, depth)
            except AccessModelError:
                gives = []
            if not gives:
                continue
            holders.append(
                Holder(
                    subject=subject,
                    relation=relation,
                    object=obj,
                    inherited_from=obj if depth else None,
                    relations=gives,
                )
            )
        return holders
