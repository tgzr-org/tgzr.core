"""``EntityViews``: saved searches seen from an entity, over an org session (V3-D66).

::

    views = EntityViews(session)
    retakes = views.create(on=project_id, name="Retakes", criteria=EntityViewCriteria(type="shot"))
    for entity in views.get(retakes, at=seq_id):
        print(entity.code)

Blocking (org queries and commands): call it from a thread in a NiceApp.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any, overload

from tgzr.orgs.contract.builtins.entities import EntityRow
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections.contract import (
    EntityViewCriteria,
    EntityViewRef,
    ListedRow,
    ViewColumn,
    ViewContents,
    ViewTable,
)

from .collections import EntityLike, Session, _Reader, entity_id
from .errors import EntityViewNotFound

__all__ = ["EntityViewContents", "EntityViews"]


class EntityViewContents(Sequence[EntityRow]):
    """A view seen from an entity: a read-only sequence of the entities passing its
    criteria below that entity, in order. ``hidden``: matches the caller may not read;
    ``problems``: what made a source give nothing (a deleted collection...)."""

    def __init__(self, ref: EntityViewRef, raw: ViewContents) -> None:
        self.ref = ref
        self.explain = raw
        self._index = {e.id: i for i, e in enumerate(raw.entities)}

    @property
    def entities(self) -> list[EntityRow]:
        return self.explain.entities

    @property
    def hidden(self) -> int:
        return self.explain.hidden

    @property
    def problems(self) -> list[str]:
        return self.explain.problems

    @property
    def criteria(self) -> EntityViewCriteria:
        return self.explain.criteria

    @property
    def columns(self) -> list[ViewColumn]:
        return self.explain.columns

    @property
    def ids(self) -> list[str]:
        return [e.id for e in self.entities]

    @overload
    def __getitem__(self, index: int) -> EntityRow: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[EntityRow]: ...

    def __getitem__(self, index: int | slice) -> EntityRow | Sequence[EntityRow]:
        return self.entities[index]

    def __len__(self) -> int:
        return len(self.entities)

    def __iter__(self) -> Iterator[EntityRow]:
        return iter(self.entities)

    def __contains__(self, entity: object) -> bool:
        return isinstance(entity, (str, EntityRow)) and entity_id(entity) in self._index

    def __repr__(self) -> str:
        return f"EntityViewContents({self.explain.name!r} at {self.explain.entity_id}, {len(self)} entities)"


class EntityViews:
    """Views over an org session (blocking)."""

    def __init__(self, session: Session) -> None:
        self._io = _Reader(session)

    @property
    def session(self) -> Session:
        return self._io.session

    def ref(self, view_id: str) -> EntityViewRef:
        return EntityViewRef(view_id)

    def create(
        self,
        *,
        on: EntityLike,
        name: str,
        criteria: EntityViewCriteria | None = None,
        columns: Sequence[ViewColumn] = (),
        group_by: Sequence[ViewColumn] = (),
        description: str = "",
    ) -> EntityViewRef:
        """Create a view bound to ``on`` (seen from there and below); ``group_by``: its
        default grouping in the app's table, outermost first."""
        payload = {
            "root_id": entity_id(on),
            "name": name,
            "description": description,
            "criteria": (criteria or EntityViewCriteria()).model_dump(mode="json", exclude_defaults=True),
            "columns": [c.model_dump(mode="json") for c in columns],
            "group_by": [c.model_dump(mode="json") for c in group_by],
        }
        result = self._io.command(contract.create_view, payload)
        return EntityViewRef(result.aggregate_id, name)

    def get(self, ref: EntityViewRef, *, at: EntityLike) -> EntityViewContents:
        """The view seen from ``at`` (its root or below): the entities below ``at`` passing its
        criteria."""
        params = {"view_id": ref.id, "entity_id": entity_id(at)}
        return EntityViewContents(ref, self._io.query(contract.view_contents, params, not_found=EntityViewNotFound))

    def table(
        self,
        ref: EntityViewRef,
        *,
        at: EntityLike,
        columns: Sequence[ViewColumn] | None = None,
        group_by: Sequence[ViewColumn] | None = None,
    ) -> ViewTable:
        """The same with each column's value, its source and whether the caller may edit it;
        the columns ``columns`` (None: the view's own), grouped by ``group_by`` (None: the
        view's own grouping), rows ordered by group."""
        params: dict[str, Any] = {"view_id": ref.id, "entity_id": entity_id(at)}
        if columns is not None:
            params["columns"] = [c.model_dump(mode="json") for c in columns]
        if group_by is not None:
            params["group_by"] = [c.model_dump(mode="json") for c in group_by]
        return self._io.query(contract.view_table, params, not_found=EntityViewNotFound)

    def list(
        self, *, at: EntityLike, containing: EntityLike | None = None, subtree: bool = False
    ) -> list[EntityViewRef]:
        """The views ``at`` sees (bound to it or above; ``subtree``: also below it), optionally
        only those giving ``containing`` (each seen from ``at``)."""
        return [EntityViewRef(r.id, r.name) for r in self.listed(at=at, containing=containing, subtree=subtree)]

    def listed(self, *, at: EntityLike, containing: EntityLike | None = None, subtree: bool = False) -> list[ListedRow]:
        params: dict[str, Any] = {
            "entity_id": entity_id(at),
            "kind": "view",
            "scope": "subtree" if subtree else "inherited",
        }
        if containing is not None:
            params["containing"] = entity_id(containing)
        return self._io.query(contract.list_, params)

    def rename(self, ref: EntityViewRef, name: str, description: str = "") -> None:
        payload = {"name": name, "description": description}
        self._io.command(contract.rename_view, payload, aggregate_id=ref.id, not_found=EntityViewNotFound)

    def set_criteria(self, ref: EntityViewRef, criteria: EntityViewCriteria) -> None:
        payload = {"criteria": criteria.model_dump(mode="json", exclude_defaults=True)}
        self._io.command(contract.set_view_criteria, payload, aggregate_id=ref.id, not_found=EntityViewNotFound)

    def set_columns(self, ref: EntityViewRef, columns: Sequence[ViewColumn]) -> None:
        payload = {"columns": [c.model_dump(mode="json") for c in columns]}
        self._io.command(contract.set_view_columns, payload, aggregate_id=ref.id, not_found=EntityViewNotFound)

    def set_group_by(self, ref: EntityViewRef, group_by: Sequence[ViewColumn]) -> None:
        """The view's default grouping (empty: not grouped)."""
        payload = {"group_by": [c.model_dump(mode="json") for c in group_by]}
        self._io.command(contract.set_view_group_by, payload, aggregate_id=ref.id, not_found=EntityViewNotFound)

    def delete(self, ref: EntityViewRef) -> None:
        self._io.command(contract.delete_view, {}, aggregate_id=ref.id, not_found=EntityViewNotFound)
