"""Levels down the entity tree (module API 2.3): what settings and entity collections fold.

A value that cascades is set at **levels**: the org root (``org:self``), then each entity from
the top down. To fold it for an entity, a module takes the chain of levels above and at the
entity, reads what each level holds, and folds them with
:func:`tgzr.orgs.contract.cascading.fold_levels`::

    from tgzr.orgs.org.levels import ORG_ROOT, chain, level_labels

    levels = chain(ctx.conn, entity_id)                 # [ORG_ROOT, <project>, <seq>, entity_id]
    levels = chain(ctx.conn, entity_id, root=seq_id)    # [<seq>, entity_id]: from an entity down
    labels = level_labels(ctx, levels, "mymodule:read") # codes of the levels the caller may read

:func:`validate_fields` checks the fields a level sets against the model.

A level the caller may not read still counts in the fold; editors name it ``inherited``
(:func:`level_name`), without its id or code.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select

__all__ = [
    "ORG_ROOT",
    "NotUnder",
    "ancestors_of",
    "chain",
    "is_under",
    "level_labels",
    "level_name",
    "validate_fields",
]

ORG_ROOT = "org:self"


class NotUnder(LookupError):
    """The entity is not the root of the chain or below it."""


def ancestors_of(conn: Any, entity_id: str) -> list[str]:
    """The entity's ancestors, from the top-level entity down (without the entity)."""
    from tgzr.orgs.org.builtin.entities import ancestors as a

    ids = conn.execute(
        select(a.c.ancestor_id).where(a.c.descendant_id == entity_id, a.c.depth > 0).order_by(a.c.depth.desc())
    ).scalars()
    return list(ids)


def is_under(conn: Any, entity_id: str, root_id: str) -> bool:
    """Whether ``entity_id`` is ``root_id`` or one of its descendants (the closure index)."""
    from tgzr.orgs.org.builtin.entities import ancestors as a

    if entity_id == root_id:
        return True
    row = conn.execute(
        select(a.c.depth).where(a.c.ancestor_id == root_id, a.c.descendant_id == entity_id, a.c.depth > 0)
    ).first()
    return row is not None


def chain(conn: Any, entity_id: str | None, *, root: str | None = None) -> list[str]:
    """The levels from the most general down to ``entity_id``.

    Without ``root``: the org root, the entity's ancestors, the entity (``None``: the org root
    alone). With ``root`` (an entity): from ``root`` down to the entity; raises
    :class:`NotUnder` when the entity is not ``root`` or below it."""
    if entity_id is None:
        if root is not None:
            raise NotUnder("the org root is not under an entity")
        return [ORG_ROOT]
    above = ancestors_of(conn, entity_id)
    if root is None:
        return [ORG_ROOT, *above, entity_id]
    if entity_id == root:
        return [entity_id]
    if root not in above:
        raise NotUnder(f"{entity_id} is not under {root}")
    return [*above[above.index(root) :], entity_id]


def level_labels(ctx: Any, levels: Sequence[str], permission: str = "entities:read") -> dict[str, str]:
    """Each entity level's code, for the levels the caller may read (``ctx``: a QueryCtx)."""
    from tgzr.orgs.org.builtin.entities import tree as t

    entity_ids = [i for i in levels if i != ORG_ROOT]
    if not entity_ids:
        return {}
    rows = ctx.conn.execute(select(t.c.id, t.c.code).where(t.c.id.in_(entity_ids), ctx.visible(t.c.id, permission)))
    return {r.id: r.code for r in rows}


def level_name(level: str, labels: Mapping[str, str]) -> str:
    """How an editor names a level: the organization, an entity's code, or ``inherited``
    (a level the caller may not read)."""
    if level == ORG_ROOT:
        return "the organization"
    return labels.get(level, "inherited")


def validate_fields(model: type[BaseModel], values: Mapping[str, Any]) -> dict[str, Any]:
    """The given fields of a level, validated by ``model`` and in its JSON form (only what
    was given, also inside entries, so unset fields stay inherited). Raises
    ``CommandRejected`` naming an unknown or invalid field."""
    from tgzr.orgs.org.modules import CommandRejected

    unknown = sorted(set(values) - set(model.model_fields))
    if unknown:
        raise CommandRejected(
            f"unknown field(s) {', '.join(unknown)} (known: {', '.join(model.model_fields)})", reason="unknown_field"
        )
    try:
        built = model.model_validate(dict(values))
    except ValidationError as e:
        problems = [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors() if err["loc"]]
        raise CommandRejected("invalid value: " + "; ".join(problems), reason="invalid_value") from None
    dumped = built.model_dump(mode="json", exclude_unset=True)
    return {k: dumped[k] for k in values}
