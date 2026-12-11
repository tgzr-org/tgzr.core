"""An entity's path to walk, over the org: ``tgzr.libs.nice``'s :class:`PathCrumbs` for entities
(client API 3.4: an app using it declares ``client_api=">=3.4,<4"``).

::

    from tgzr.edge.nice_client.entity_path import EntityPath

    EntityPath(session, chain, on_pick=lambda e: ui.navigate.to(f"...?at={e.id}"), top=root_id)
    await EntityPath.load(session, entity_id, on_pick=...)  # reads the chain first

``chain`` is an ``entities.path`` result (root first, the entity last): read it with the page's
other data, then build the path without waiting. Each code goes up to that entity, each ``/``
lists the children of the code before it (by name; read when it opens): siblings to go
across, the last one's children to go down. ``on_pick`` gets an
:class:`EntityRef` with its readable path. ``top``: the codes above it show but are not picked
(the entity a view is bound to, say).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from nicegui import run
from tgzr.libs.nice.controls.path_crumbs import Crumb, PathCrumbs
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR, EntityRef, EntityRow

__all__ = ["EntityPath"]


class EntityPath(PathCrumbs):
    """Markers as :class:`PathCrumbs` (``marker`` default ``entity-path``): the codes
    ``<marker>-crumb-<i>``, ``<marker>-under-<i>``, the children ``<marker>-child-<code>``."""

    def __init__(
        self,
        session: Any,
        chain: Sequence[EntityRow],
        *,
        on_pick: Callable[[EntityRef], Any],
        top: str | None = None,
        marker: str = "entity-path",
    ) -> None:
        self._session = session
        self._entity_pick = on_pick
        self._refs: dict[str, EntityRef] = {}
        ids = [r.id for r in chain]
        above = set(ids[: ids.index(top)]) if top in ids else set()
        crumbs = []
        for i, row in enumerate(chain):
            self._refs[row.id] = EntityRef.from_path(chain[: i + 1])
            crumbs.append(Crumb(row.id, row.code, detail=row.name, enabled=row.id not in above))
        super().__init__(crumbs, children=self._children, on_pick=self._picked, marker=marker)

    @classmethod
    async def load(cls, session: Any, entity_id: str, **kw: Any) -> EntityPath:
        """Read the entity's path from the org, then build it."""
        chain = await run.io_bound(session.q, entities.path, {"id": entity_id})
        return cls(session, chain or [], **kw)

    async def _children(self, crumb: Crumb) -> list[Crumb]:
        rows = await run.io_bound(self._session.q, entities.children, {"parent_id": crumb.id}) or []
        base = self._refs[crumb.id].path
        found = []
        for row in rows:
            self._refs[row.id] = EntityRef.from_row(row, f"{base}{PATH_SEPARATOR}{row.code}")
            found.append(Crumb(row.id, row.code, detail=row.name or row.code))
        return found

    def _picked(self, crumb: Crumb) -> Any:
        return self._entity_pick(self._refs[crumb.id])
