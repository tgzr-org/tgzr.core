"""Test code using collections and views without an org (V3-D66)::

    from tgzr.libs.entity_collections import EntityCollections
    from tgzr.libs.entity_collections.testing import FakeOrg

    org = FakeOrg(types=[review])
    px = org.add("project", "PX")
    sh010 = org.add("shot", "SH010", org.add("episode", "EP01", px))
    cols = EntityCollections(org)
    week50 = cols.create(review, on=px, name="Week 50", members=[sh010])

``FakeOrg`` answers the module's commands and queries like the org: the same fold
(:mod:`tgzr.orgs.modules.entity_collections.fold`), the same refusals and reasons; views over
its tree. Not modelled: permissions (everything is readable and writable), settings columns
and ``view_table``.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, ValidationError
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.contract.builtins.entities import EntityRow, attribute_at
from tgzr.orgs.contract.builtins.settings import FieldSource
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections.contract import (
    MAX_MEMBERS,
    MAX_VIEW_RESULTS,
    ChangeLevel,
    CollectionContents,
    CreateEntityCollection,
    CreateEntityView,
    EntityCollectionType,
    EntityViewCriteria,
    IgnoredItem,
    LevelRow,
    ListedRow,
    MemberRow,
    TypeRow,
    ViewContents,
)
from tgzr.orgs.modules.entity_collections.fold import Folded, Level, MemberOrder, fold_collection

__all__ = ["FakeOrg"]


def _rejected(message: str, reason: str) -> ProblemError:
    return ProblemError.of("rejected", message, reason=reason)


def _not_found(message: str) -> ProblemError:
    return ProblemError.of("not_found", message)


def _known(model: type[BaseModel], fields: Iterable[str]) -> None:
    unknown = sorted(set(fields) - set(model.model_fields))
    if unknown:
        raise _rejected(f"unknown field(s) {', '.join(unknown)}", "unknown_field")


def _values(model: type[BaseModel], values: Mapping[str, Any]) -> dict[str, Any]:
    _known(model, values)
    try:
        instance = model.model_validate(dict(values))
    except ValidationError as exc:
        raise _rejected(str(exc), "invalid_value") from None
    return instance.model_dump(mode="json", include=set(values))


def _sort_value(value: Any) -> tuple[int, Any]:
    if value is None:
        return (2, "")
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, value)
    return (1, str(value).lower())


class FakeOrg:
    """An org's tree with entity collections and views, in memory (a ``Session``)."""

    def __init__(self, types: Iterable[EntityCollectionType[Any, Any]] = ()) -> None:
        self.types: dict[str, EntityCollectionType[Any, Any]] = {contract.basic.name: contract.basic}
        self.types.update({t.name: t for t in types})
        self.rows: dict[str, EntityRow] = {}
        self.collections: dict[str, dict[str, Any]] = {}
        self.views: dict[str, dict[str, Any]] = {}
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self._ids = itertools.count(1)
        self._position = 0

    # -- the tree --------------------------------------------------------------------------------

    def add(
        self,
        type_name: str,
        code: str,
        parent: str | None = None,
        *,
        status: str = "",
        attributes: Mapping[str, Any] | None = None,
        archived: bool = False,
    ) -> str:
        """Add an entity; returns its id."""
        eid = f"{type_name}-{next(self._ids)}"
        path = f"{self.rows[parent].path if parent else ''}/{eid}"
        self.rows[eid] = EntityRow(
            id=eid,
            type=type_name,
            code=code,
            name=code,
            parent_id=parent,
            path=path,
            depth=path.count("/") - 1,
            status=status,
            archived=archived,
            attributes=dict(attributes or {}),
        )
        return eid

    def update(self, entity_id: str, **changes: Any) -> None:
        """Change an entity's ``status``, ``attributes``, ``archived``..."""
        self.rows[entity_id] = self.rows[entity_id].model_copy(update=changes)

    def _ids_of(self, entity_id: str) -> list[str]:
        return [i for i in self.rows[entity_id].path.split("/") if i]

    def _under(self, entity_id: str, root_id: str) -> bool:
        return entity_id in self.rows and root_id in self._ids_of(entity_id)

    def _entity(self, entity_id: str) -> EntityRow:
        row = self.rows.get(entity_id)
        if row is None or row.archived:
            raise _rejected(f"no entity {entity_id} (or it is archived)", "unknown_entity")
        return row

    # -- the session ------------------------------------------------------------------------------

    def command(self, ref: Any, payload: Any = None, *, aggregate_id: str | None = None) -> Any:
        data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else dict(payload or {})
        self.commands.append((ref.name, data))
        handler = {
            contract.create_collection.name: self._create_collection,
            contract.rename_collection.name: self._rename_collection,
            contract.delete_collection.name: self._delete_collection,
            contract.change_level.name: self._change_level,
            contract.create_view.name: self._create_view,
            contract.rename_view.name: self._rename_view,
            contract.set_view_criteria.name: self._set_view_criteria,
            contract.set_view_columns.name: self._set_view_columns,
            contract.set_view_group_by.name: self._set_view_group_by,
            contract.delete_view.name: self._delete_view,
        }.get(ref.name)
        if handler is None:
            raise LookupError(f"FakeOrg runs no {ref.name!r}")
        agg = handler(data, aggregate_id)
        self._position += 1
        return SimpleNamespace(aggregate_id=agg, position=self._position, replayed=False)

    def query(self, ref: Any, params: Any = None, *, min_position: int | None = None) -> Any:
        data = params.model_dump(mode="json") if isinstance(params, BaseModel) else dict(params or {})
        handler = {
            contract.types.name: self._types,
            contract.list_.name: self._list,
            contract.contents.name: self._contents,
            contract.levels.name: self._levels_query,
            contract.view_contents.name: self._view_contents,
        }.get(ref.name)
        if handler is None:
            raise LookupError(f"FakeOrg answers no {ref.name!r}")
        return handler(data)

    # -- collections ------------------------------------------------------------------------------

    def _type(self, name: str) -> EntityCollectionType[Any, Any]:
        t = self.types.get(name)
        if t is None:
            raise _rejected(f"no collection type {name!r} is installed", "unknown_collection_type")
        return t

    def _check_name(self, table: Mapping[str, Mapping[str, Any]], root_id: str, name: str, other: str | None) -> None:
        for key, c in table.items():
            if key != other and c["root_id"] == root_id and c["name"].lower() == name.lower():
                raise _rejected(f"{name!r} is already bound to this entity", "name_taken")

    def _check_member(self, eid: str, root_id: str, ctype: EntityCollectionType[Any, Any]) -> None:
        row = self._entity(eid)
        if not self._under(eid, root_id):
            raise _rejected(f"{row.code} is not under the collection's root", "member_outside_root")
        if not ctype.accepts_type(row.type):
            raise _rejected(f"a {ctype.title} collection does not accept a {row.type}", "entity_type_not_accepted")

    def _collection(self, collection_id: str) -> dict[str, Any]:
        c = self.collections.get(collection_id)
        if c is None:
            raise _rejected(f"no entity collection {collection_id}", "collection_not_found")
        return c

    def _create_collection(self, data: dict[str, Any], _: str | None) -> str:
        p = CreateEntityCollection.model_validate(data)
        ctype = self._type(p.type)
        attributes = _values(ctype.attributes_model, p.attributes)
        self._entity(p.root_id)
        self._check_name(self.collections, p.root_id, p.name, None)
        if len(set(p.members)) != len(p.members):
            raise _rejected("a member is listed twice", "already_member")
        for m in p.members:
            self._check_member(m, p.root_id, ctype)
        cid = f"collection-{next(self._ids)}"
        self.collections[cid] = {
            "type": p.type,
            "root_id": p.root_id,
            "name": p.name,
            "description": p.description,
            "levels": {
                p.root_id: Level(
                    p.root_id, [{"op": "add", "entity_id": m, "anchor": "last"} for m in p.members], attributes, {}
                )
            },
        }
        return cid

    def _rename_collection(self, data: dict[str, Any], cid: str | None) -> str:
        c = self.collections.get(cid or "")
        if c is None:
            raise _not_found(f"no entity collection {cid}")
        self._check_name(self.collections, c["root_id"], data["name"], cid)
        c.update(name=data["name"], description=data.get("description", ""))
        return str(cid)

    def _delete_collection(self, data: dict[str, Any], cid: str | None) -> str:
        if self.collections.pop(cid or "", None) is None:
            raise _not_found(f"no entity collection {cid}")
        return str(cid)

    def _chain(self, c: Mapping[str, Any], entity_id: str) -> list[str]:
        if entity_id not in self.rows or not self._under(entity_id, c["root_id"]):
            raise _rejected(f"{entity_id} is not the collection's root or below it", "level_outside_root")
        ids = self._ids_of(entity_id)
        return ids[ids.index(c["root_id"]) :]

    def fold(self, collection_id: str, entity_id: str) -> Folded:
        """The collection folded at ``entity_id``, as the org folds it."""
        c = self._collection(collection_id)
        ctype = self.types.get(c["type"])
        levels = [c["levels"][i] for i in self._chain(c, entity_id) if i in c["levels"]]
        return fold_collection(
            levels,
            attributes_model=ctype.attributes_model if ctype else None,
            member_model=ctype.member_model if ctype else None,
        )

    def _change_level(self, data: dict[str, Any], _: str | None) -> str:
        p = ChangeLevel.model_validate(data)
        c = self._collection(p.collection_id)
        ctype = self.types.get(c["type"])
        if ctype is None:
            raise _rejected(f"the collection type {c['type']!r} is not installed", "type_not_installed")
        order = MemberOrder(self.fold(p.collection_id, p.entity_id).members)
        old = c["levels"].get(p.entity_id) or Level(p.entity_id, [], {}, {})
        operations = list(old.operations)
        attributes = dict(old.attributes)
        member_attributes = {k: dict(v) for k, v in old.member_attributes.items()}
        for op in p.operations:
            if op.op == "set_attributes":
                attributes.update(_values(ctype.attributes_model, op.values))
            elif op.op == "unset_attributes":
                _known(ctype.attributes_model, op.fields)
                attributes = {k: v for k, v in attributes.items() if k not in op.fields}
            elif op.op in ("add", "move", "remove"):
                if op.op == "add":
                    self._check_member(op.entity_id, c["root_id"], ctype)
                item = op.model_dump(mode="json")
                skipped = order.apply(item)
                if skipped is not None:
                    raise _rejected(f"{skipped[1]}: {skipped[0]}", skipped[0])
                operations.append(item)
            elif op.op == "set_member_attributes":
                if op.entity_id not in order:
                    raise _rejected(f"{op.entity_id} is not a member here", "not_a_member")
                member_attributes.setdefault(op.entity_id, {}).update(_values(ctype.member_model, op.values))
            else:
                if op.entity_id not in order:
                    raise _rejected(f"{op.entity_id} is not a member here", "not_a_member")
                _known(ctype.member_model, op.fields)
                kept = {k: v for k, v in member_attributes.get(op.entity_id, {}).items() if k not in op.fields}
                member_attributes[op.entity_id] = kept
        if len(order.members) > MAX_MEMBERS:
            raise _rejected(f"a collection holds at most {MAX_MEMBERS} members", "too_many_members")
        c["levels"][p.entity_id] = Level(p.entity_id, operations, attributes, member_attributes)
        return f"level-{p.collection_id}-{p.entity_id}"

    def _source(self, level: str) -> FieldSource:
        return FieldSource(level=level, label=self.rows[level].code if level in self.rows else level)

    def _contents(self, data: dict[str, Any]) -> CollectionContents:
        c = self._collection(data["collection_id"])
        at = data["entity_id"]
        f = self.fold(data["collection_id"], at)
        ignored = [IgnoredItem(level=lvl, label=self._source(lvl).label, what=w, reason=r) for lvl, w, r in f.ignored]
        members = []
        for m in f.members:
            row = self.rows.get(m)
            if row is None or row.archived or not self._under(m, c["root_id"]):
                ignored.append(IgnoredItem(level=c["root_id"], label="", what=f"member {m}", reason="hidden while so"))
                continue
            members.append(
                MemberRow(
                    entity=row,
                    attributes=f.member_attributes.get(m, {}),
                    sources={k: self._source(v) for k, v in f.member_sources.get(m, {}).items()},
                    added_by=self._source(f.added_by.get(m) or c["root_id"]),
                )
            )
        return CollectionContents(
            id=data["collection_id"],
            type=c["type"],
            type_installed=c["type"] in self.types,
            name=c["name"],
            description=c["description"],
            root_id=c["root_id"],
            entity_id=at,
            attributes=f.attributes,
            attribute_sources={k: self._source(v) for k, v in f.attribute_sources.items()},
            members=members,
            ignored=ignored,
        )

    def _levels_query(self, data: dict[str, Any]) -> list[LevelRow]:
        c = self._collection(data["collection_id"])
        out = []
        for lvl in self._chain(c, data["entity_id"]):
            level = c["levels"].get(lvl)
            out.append(
                LevelRow(
                    level=lvl,
                    label=self._source(lvl).label,
                    operations=[dict(o) for o in level.operations] if level else [],
                    attributes=dict(level.attributes) if level else {},
                    member_attributes={k: dict(v) for k, v in level.member_attributes.items()} if level else {},
                )
            )
        return out

    def _types(self, _: dict[str, Any]) -> list[TypeRow]:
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
            for t in self.types.values()
        ]

    # -- views ------------------------------------------------------------------------------------------

    def _view(self, view_id: str | None) -> dict[str, Any]:
        v = self.views.get(view_id or "")
        if v is None:
            raise _rejected(f"no entity view {view_id}", "view_not_found")
        return v

    def _check_sources(self, root_id: str, criteria: EntityViewCriteria) -> None:
        above = set(self._ids_of(root_id))
        for s in criteria.in_collections:
            if self._collection(s.collection_id)["root_id"] not in above:
                raise _rejected("a view reads collections bound to its root or above", "source_not_visible")

    def _create_view(self, data: dict[str, Any], _: str | None) -> str:
        p = CreateEntityView.model_validate(data)
        self._entity(p.root_id)
        self._check_name(self.views, p.root_id, p.name, None)
        self._check_sources(p.root_id, p.criteria)
        vid = f"view-{next(self._ids)}"
        self.views[vid] = {
            "root_id": p.root_id,
            "name": p.name,
            "description": p.description,
            "criteria": p.criteria,
            "columns": list(p.columns),
            "group_by": list(p.group_by),
        }
        return vid

    def _existing_view(self, vid: str | None) -> dict[str, Any]:
        v = self.views.get(vid or "")
        if v is None:
            raise _not_found(f"no entity view {vid}")
        return v

    def _rename_view(self, data: dict[str, Any], vid: str | None) -> str:
        v = self._existing_view(vid)
        self._check_name(self.views, v["root_id"], data["name"], vid)
        v.update(name=data["name"], description=data.get("description", ""))
        return str(vid)

    def _set_view_criteria(self, data: dict[str, Any], vid: str | None) -> str:
        v = self._existing_view(vid)
        criteria = EntityViewCriteria.model_validate(data["criteria"])
        self._check_sources(v["root_id"], criteria)
        v["criteria"] = criteria
        return str(vid)

    def _set_view_columns(self, data: dict[str, Any], vid: str | None) -> str:
        v = self._existing_view(vid)
        v["columns"] = list(contract.SetViewColumns.model_validate(data).columns)
        return str(vid)

    def _set_view_group_by(self, data: dict[str, Any], vid: str | None) -> str:
        v = self._existing_view(vid)
        v["group_by"] = list(contract.SetViewGroupBy.model_validate(data).group_by)
        return str(vid)

    def _delete_view(self, data: dict[str, Any], vid: str | None) -> str:
        self._existing_view(vid)
        del self.views[str(vid)]
        return str(vid)

    def evaluate(self, view_id: str, entity_id: str) -> tuple[list[EntityRow], list[str]]:
        """A view's entities seen from ``entity_id``, and its problems."""
        v = self._view(view_id)
        if not self._under(entity_id, v["root_id"]):
            raise _rejected(f"{entity_id} is not the view's root or below it", "level_outside_root")
        criteria: EntityViewCriteria = v["criteria"]
        base = self.rows[entity_id].depth
        rows = [
            r
            for r in self.rows.values()
            if r.id != entity_id
            and self._under(r.id, entity_id)
            and not r.archived
            and criteria.matches(r, [self.rows[i] for i in self._ids_of(r.id)[:-1]])
            and (criteria.depth is None or r.depth - base <= criteria.depth)
        ]
        problems: list[str] = []
        first_order: dict[str, int] = {}
        for i, s in enumerate(criteria.in_collections):
            if s.collection_id not in self.collections:
                problems.append(f"the source collection {s.collection_id} was deleted: nothing matches")
                rows = []
                break
            f = self.fold(s.collection_id, entity_id)
            members = (
                []
                if not all(a.matches(f.attributes) for a in s.attributes)
                else [
                    m for m in f.members if all(a.matches(f.member_attributes.get(m, {})) for a in s.member_attributes)
                ]
            )
            if i == 0:
                first_order = {m: n for n, m in enumerate(members)}
            rows = [r for r in rows if r.id in set(members)]
        rows = self._order(rows, criteria.order_by or ["path", "code"], first_order)
        if len(rows) > MAX_VIEW_RESULTS:
            raise _rejected(f"more than {MAX_VIEW_RESULTS} entities: narrow the criteria", "view_too_large")
        return rows, problems

    def _order(self, rows: list[EntityRow], order_by: Sequence[str], first_order: Mapping[str, int]) -> list[EntityRow]:
        out = sorted(rows, key=lambda r: r.id)
        for key in reversed(order_by):
            name = key.lstrip("-")

            def value(r: EntityRow, name: str = name) -> Any:
                if name == "collection":
                    return first_order.get(r.id, len(first_order))
                if name == "path":
                    return tuple(self.rows[i].code.lower() for i in self._ids_of(r.id))
                if name.startswith("attributes."):
                    return _sort_value(attribute_at(r.attributes, name.split(".", 1)[1]))
                return _sort_value(getattr(r, name))

            out.sort(key=value, reverse=key.startswith("-"))
        return out

    def _view_contents(self, data: dict[str, Any]) -> ViewContents:
        v = self._view(data["view_id"])
        rows, problems = self.evaluate(data["view_id"], data["entity_id"])
        return ViewContents(
            id=data["view_id"],
            name=v["name"],
            description=v["description"],
            root_id=v["root_id"],
            entity_id=data["entity_id"],
            criteria=v["criteria"],
            columns=v["columns"],
            group_by=v["group_by"],
            entities=rows,
            problems=problems,
        )

    # -- listing ----------------------------------------------------------------------------------------

    def _list(self, data: dict[str, Any]) -> list[ListedRow]:
        at = data["entity_id"]
        above = self._ids_of(at)
        subtree = data.get("scope") == "subtree"
        containing = data.get("containing")

        def visible(root_id: str) -> bool:
            return root_id in above or (subtree and self._under(root_id, at))

        def seen_from(root_id: str) -> str:
            return at if root_id in above else root_id

        out: list[ListedRow] = []
        if data.get("kind") in (None, "collection"):
            for cid, c in self.collections.items():
                if not visible(c["root_id"]) or (data.get("type") and c["type"] != data["type"]):
                    continue
                if containing is not None and containing not in {
                    m.entity.id
                    for m in self._contents({"collection_id": cid, "entity_id": seen_from(c["root_id"])}).members
                }:
                    continue
                t = self.types.get(c["type"])
                out.append(
                    ListedRow(
                        id=cid,
                        kind="collection",
                        name=c["name"],
                        description=c["description"],
                        root_id=c["root_id"],
                        root_code=self.rows[c["root_id"]].code,
                        type=c["type"],
                        type_title=t.title if t else c["type"],
                        type_installed=t is not None,
                    )
                )
        if data.get("kind") in (None, "view") and not data.get("type"):
            for vid, v in self.views.items():
                if not visible(v["root_id"]):
                    continue
                if containing is not None and containing not in {
                    r.id for r in self.evaluate(vid, seen_from(v["root_id"]))[0]
                }:
                    continue
                out.append(
                    ListedRow(
                        id=vid,
                        kind="view",
                        name=v["name"],
                        description=v["description"],
                        root_id=v["root_id"],
                        root_code=self.rows[v["root_id"]].code,
                    )
                )
        depth = {r: i for i, r in enumerate(above)}
        return sorted(out, key=lambda r: (r.kind, depth.get(r.root_id, len(depth)), r.name.lower()))
