"""The reference implementation of access (entities-and-access.md, "Checking").

A recursive SQL CTE over ``access_tuples`` and ``entities_ancestors`` that
evaluates the model rule by rule, independently of the closure index:

- every tuple holds (on entities, only once the entity exists);
- ``includes``: ``o#R`` holds ``s`` if ``o#R'`` does, for every ``R'`` that ``R`` includes;
- ``inherit_from: parent``: ``child#R`` holds ``s`` if ``parent#R`` does (depth-1
  rows of ``entities_ancestors``);
- a principal is in a userset ``o#r`` if ``o#r`` holds one of their subject sets.

Used by tests only, to verify the index. It is slow by design.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Connection, Table, bindparam, text

from .closure import ENTITIES_ANCESTORS
from .model import PARENT, AuthorizationModel, Bindings
from .tuples import parse_object

__all__ = [
    "reference_check",
    "reference_holds",
    "reference_subject_sets",
    "reference_visible",
]


def _ctes(model: AuthorizationModel, ancestors: Table, params: dict[str, Any]) -> str:
    edges: list[tuple[str, str, str, str]] = []
    for tname, tdef in sorted(model.types.items()):
        for rname, rdef in sorted(tdef.relations.items()):
            if rname == PARENT:
                continue
            edges += [(tname, inc, rname, "inc") for inc in rdef.includes]
            if rdef.inherit_from == PARENT:
                edges.append((tname, rname, rname, "inh"))
    if not edges:
        edges.append(("", "", "", "none"))
    rows: list[str] = []
    for i, (ot, src, dst, kind) in enumerate(edges):
        params.update({f"e{i}_ot": ot, f"e{i}_src": src, f"e{i}_dst": dst, f"e{i}_kind": kind})
        rows.append(
            f"SELECT CAST(:e{i}_ot AS TEXT) AS ot, CAST(:e{i}_src AS TEXT) AS src, "
            f"CAST(:e{i}_dst AS TEXT) AS dst, CAST(:e{i}_kind AS TEXT) AS kind"
        )
    params["tree_type"] = (model.tree_types() or ["entity"])[0]
    anc = ancestors.name
    return f"""
edges AS ({" UNION ALL ".join(rows)}),
holds(ot, oi, rel, subj) AS (
    SELECT CAST(t.object_type AS TEXT), CAST(t.object_id AS TEXT), CAST(t.relation AS TEXT), CAST(t.subject AS TEXT)
    FROM access_tuples t
    WHERE t.object_type <> :tree_type
       OR EXISTS (SELECT 1 FROM {anc} x WHERE x.ancestor_id = t.object_id AND x.descendant_id = t.object_id)
    UNION
    SELECT h.ot,
           CASE WHEN e.kind = 'inc' THEN h.oi ELSE CAST(a.descendant_id AS TEXT) END,
           e.dst,
           h.subj
    FROM holds h
    JOIN edges e ON e.ot = h.ot AND e.src = h.rel
    LEFT JOIN {anc} a ON e.kind = 'inh' AND a.ancestor_id = h.oi AND a.depth = 1
    WHERE e.kind = 'inc' OR a.descendant_id IS NOT NULL
)"""


def _sets_cte(subjects: list[str], params: dict[str, Any]) -> str:
    base = [f"SELECT CAST(:s{i} AS TEXT) AS x" for i in range(len(subjects))] or ["SELECT CAST('' AS TEXT) AS x"]
    params.update({f"s{i}": s for i, s in enumerate(subjects)})
    return f"""
sets(x) AS (
    {" UNION ".join(base)}
    UNION
    SELECT h.ot || ':' || h.oi || '#' || h.rel FROM holds h JOIN sets s ON h.subj = s.x
)"""


def reference_holds(
    conn: Connection, model: AuthorizationModel, ancestors: Table = ENTITIES_ANCESTORS
) -> set[tuple[str, str, str, str]]:
    """Every ``(object_type, object_id, relation, subject_set)`` that holds: what
    ``access_closure`` must contain."""
    params: dict[str, Any] = {}
    sql = f"WITH RECURSIVE {_ctes(model, ancestors, params)} SELECT ot, oi, rel, subj FROM holds"
    return {(r[0], r[1], r[2], r[3]) for r in conn.execute(text(sql), params)}


def reference_subject_sets(
    conn: Connection, model: AuthorizationModel, subjects: Iterable[str], ancestors: Table = ENTITIES_ANCESTORS
) -> set[str]:
    params: dict[str, Any] = {}
    subs = sorted(set(subjects))
    sql = f"WITH RECURSIVE {_ctes(model, ancestors, params)}, {_sets_cte(subs, params)} SELECT x FROM sets"
    return {r[0] for r in conn.execute(text(sql), params) if r[0] != "" or "" in subs}


def reference_check(
    conn: Connection,
    model: AuthorizationModel,
    subjects: Iterable[str],
    permission: str,
    object: str,
    bindings: Bindings,
    ancestors: Table = ENTITIES_ANCESTORS,
) -> bool:
    ref = parse_object(object)
    rels = list(bindings.relations_for(permission, ref.type)) or [""]
    org_rels = ["admin", *bindings.org_relations_for(permission, ref.type)]
    params: dict[str, Any] = {"ot": ref.type, "oi": ref.id, "rels": rels, "orgrels": org_rels}
    subs = sorted(set(subjects))
    sql = f"""WITH RECURSIVE {_ctes(model, ancestors, params)}, {_sets_cte(subs, params)}
SELECT 1 FROM holds h JOIN sets s ON h.subj = s.x
WHERE (h.ot = :ot AND h.oi = :oi AND h.rel IN :rels) OR (h.ot = 'org' AND h.oi = 'self' AND h.rel IN :orgrels)
LIMIT 1"""
    stmt = text(sql).bindparams(bindparam("rels", expanding=True), bindparam("orgrels", expanding=True))
    return conn.execute(stmt, params).first() is not None


def reference_visible(
    conn: Connection,
    model: AuthorizationModel,
    object_type: str,
    permission: str,
    subjects: Iterable[str],
    bindings: Bindings,
    ancestors: Table = ENTITIES_ANCESTORS,
    *,
    holds: set[tuple[str, str, str, str]] | None = None,
    sets: set[str] | None = None,
) -> set[str]:
    """The ids of ``object_type`` objects on which ``subjects`` hold ``permission``.
    ``holds`` and ``sets`` (from the functions above) may be passed to save queries."""
    if sets is None:
        sets = reference_subject_sets(conn, model, subjects, ancestors)
    if holds is None:
        holds = reference_holds(conn, model, ancestors)
    org_rels = {"admin", *bindings.org_relations_for(permission, object_type)}
    if any(ot == "org" and oi == "self" and rel in org_rels and s in sets for ot, oi, rel, s in holds):
        if object_type == (model.tree_types() or ["entity"])[0]:
            rows = conn.execute(text(f"SELECT descendant_id FROM {ancestors.name} WHERE depth = 0"))
            return {r[0] for r in rows}
        return {oi for ot, oi, _, _ in holds if ot == object_type}
    rels = set(bindings.relations_for(permission, object_type))
    return {oi for ot, oi, rel, s in holds if ot == object_type and rel in rels and s in sets}
