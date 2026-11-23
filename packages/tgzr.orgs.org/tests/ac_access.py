"""Helpers for the access tests: a stand-in for the entities builtin's tree tables
(``entities_tree``, ``entities_ancestors``) and a driver feeding events to the
closure projection in the order the org runs them (tree first, then access)."""

from __future__ import annotations

import itertools
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Column, Connection, Index, Integer, MetaData, String, Table, and_, delete, insert, select, update
from tgzr.orgs.contract import StoredEvent
from tgzr.orgs.contract.builtins.access import (
    BindingSet,
    TupleDeleted,
    TupleWritten,
    tuple_stream_id,
)
from tgzr.orgs.contract.builtins.entities import EntityCreated, EntityMoved
from tgzr.orgs.org.access import (
    BUILTIN_MODEL,
    AccessClosureProjection,
    AccessIndex,
    AuthorizationModel,
    access_md,
)

tree_md = MetaData()
entities_tree = Table(
    "entities_tree",
    tree_md,
    Column("id", String(36), primary_key=True),
    Column("type", String(40), nullable=False),
    Column("parent_id", String(36), nullable=True, index=True),
    Column("path", String(2000), nullable=False),
    Column("depth", Integer, nullable=False),
)
entities_ancestors = Table(
    "entities_ancestors",
    tree_md,
    Column("ancestor_id", String(36), primary_key=True),
    Column("descendant_id", String(36), primary_key=True),
    Column("depth", Integer, nullable=False),
    Index("ix_entities_ancestors_descendant", "descendant_id", "depth"),
)


def create_all(conn: Connection) -> None:
    tree_md.create_all(conn)
    access_md.create_all(conn)


def clear_all(conn: Connection) -> None:
    for md in (access_md, tree_md):
        for t in reversed(md.sorted_tables):
            conn.execute(delete(t))


def tree_create(conn: Connection, entity_id: str, type_: str, parent_id: str | None) -> None:
    """What the entities tree projection does on ``Created``."""
    a = entities_ancestors
    if parent_id is None:
        path, depth = f"/{entity_id}", 0
    else:
        prow = conn.execute(
            select(entities_tree.c.path, entities_tree.c.depth).where(entities_tree.c.id == parent_id)
        ).one()
        path, depth = f"{prow.path}/{entity_id}", prow.depth + 1
    conn.execute(insert(entities_tree).values(id=entity_id, type=type_, parent_id=parent_id, path=path, depth=depth))
    conn.execute(insert(a).values(ancestor_id=entity_id, descendant_id=entity_id, depth=0))
    if parent_id is not None:
        rows = conn.execute(select(a.c.ancestor_id, a.c.depth).where(a.c.descendant_id == parent_id)).all()
        if rows:
            conn.execute(
                insert(a),
                [{"ancestor_id": r.ancestor_id, "descendant_id": entity_id, "depth": r.depth + 1} for r in rows],
            )


def tree_move(conn: Connection, entity_id: str, new_parent: str | None) -> None:
    """What the entities tree projection does on ``Moved`` (closure-table subtree move)."""
    a = entities_ancestors
    sub = conn.execute(select(a.c.descendant_id, a.c.depth).where(a.c.ancestor_id == entity_id)).all()
    sub_ids = [r.descendant_id for r in sub]
    # Drop the links from outside ancestors into the subtree.
    outside = conn.execute(
        select(a.c.ancestor_id).where(a.c.descendant_id == entity_id, a.c.ancestor_id != entity_id)
    ).scalars()
    outside_ids = list(outside)
    if outside_ids:
        conn.execute(delete(a).where(and_(a.c.ancestor_id.in_(outside_ids), a.c.descendant_id.in_(sub_ids))))
    if new_parent is not None:
        ups = conn.execute(select(a.c.ancestor_id, a.c.depth).where(a.c.descendant_id == new_parent)).all()
        conn.execute(
            insert(a),
            [
                {"ancestor_id": u.ancestor_id, "descendant_id": s.descendant_id, "depth": u.depth + 1 + s.depth}
                for u in ups
                for s in sub
            ],
        )
    conn.execute(update(entities_tree).where(entities_tree.c.id == entity_id).values(parent_id=new_parent))
    # Paths and depths, from the ancestors.
    for sid in sub_ids:
        chain = conn.execute(
            select(a.c.ancestor_id).where(a.c.descendant_id == sid).order_by(a.c.depth.desc())
        ).scalars()
        ids = list(chain)
        conn.execute(
            update(entities_tree).where(entities_tree.c.id == sid).values(path="/" + "/".join(ids), depth=len(ids) - 1)
        )


def is_descendant(conn: Connection, ancestor: str, descendant: str) -> bool:
    a = entities_ancestors
    q = select(a.c.depth).where(a.c.ancestor_id == ancestor, a.c.descendant_id == descendant)
    return conn.execute(q).first() is not None


_positions = itertools.count(1)


def event(event_type: str, stream_type: str, stream_id: str, data: dict[str, Any], access_object: str) -> StoredEvent:
    return StoredEvent(
        position=next(_positions),
        event_id=str(uuid.uuid4()),
        stream_type=stream_type,
        stream_id=stream_id,
        stream_version=1,
        event_type=event_type,
        schema_version=1,
        occurred_at=datetime.now(UTC),
        actor="test",
        module="access",
        access_object=access_object,
        data=data,
    )


class World:
    """Drives the tree helpers and the closure projection with real events."""

    def __init__(self, conn: Connection, model: AuthorizationModel = BUILTIN_MODEL) -> None:
        self.conn = conn
        self.model = model
        self.projection = AccessClosureProjection(model, ancestors=entities_ancestors)
        self.index = AccessIndex(model, ancestors=entities_ancestors)

    def create(self, entity_id: str, parent_id: str | None = None, type_: str = "project") -> str:
        tree_create(self.conn, entity_id, type_, parent_id)
        data = EntityCreated(type=type_, code=entity_id, name=entity_id, parent_id=parent_id).model_dump(mode="json")
        ev = event(EntityCreated.TOPIC, "entities.Entity", entity_id, data, f"entity:{entity_id}")
        self.projection.handle(self.conn, [ev])
        return entity_id

    def move(self, entity_id: str, new_parent: str | None) -> None:
        old = self.conn.execute(select(entities_tree.c.parent_id).where(entities_tree.c.id == entity_id)).scalar()
        tree_move(self.conn, entity_id, new_parent)
        data = EntityMoved(parent_id=new_parent, old_parent_id=old).model_dump(mode="json")
        ev = event(EntityMoved.TOPIC, "entities.Entity", entity_id, data, f"entity:{entity_id}")
        self.projection.handle(self.conn, [ev])

    def grant(self, obj: str, relation: str, subject: str) -> None:
        self._tuple(TupleWritten.TOPIC, obj, relation, subject)

    def revoke(self, obj: str, relation: str, subject: str) -> None:
        self._tuple(TupleDeleted.TOPIC, obj, relation, subject)

    def _tuple(self, topic: str, obj: str, relation: str, subject: str) -> None:
        data = {"object": obj, "relation": relation, "subject": subject}
        ev = event(topic, "access.Tuple", tuple_stream_id(obj, relation, subject), data, obj)
        self.projection.handle(self.conn, [ev])

    def set_binding(self, permission: str, bindings: dict[str, list[str]]) -> None:
        data = BindingSet(permission=permission, bindings=bindings).model_dump(mode="json")
        ev = event(BindingSet.TOPIC, "access.Binding", permission, data, "org:self")
        self.projection.handle(self.conn, [ev])
