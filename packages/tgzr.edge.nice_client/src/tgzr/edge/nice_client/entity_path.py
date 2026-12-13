"""An entity's path to walk and act on, over the org: ``tgzr.libs.nice``'s :class:`PathCrumbs` for
entities (client API 3.4; its actions 3.5: an app using them declares ``client_api=">=3.5,<4"``).

::

    from tgzr.edge.nice_client.entity_path import EntityPath

    EntityPath(session, chain, on_pick=lambda e: ui.navigate.to(f"...?at={e.id}"), top=root_id)
    await EntityPath.load(session, entity_id, on_pick=...)  # reads the chain first

``chain`` is an ``entities.path`` result (root first, the entity last): read it with the page's
other data, then build the path without waiting. Each code goes up to that entity, each ``/``
lists the children of the code before it (by name; read when it opens): siblings to go
across, the last one's children to go down. ``on_pick`` gets an
:class:`EntityRef` with its readable path. ``top``: the codes above it show but are not picked
(the entity a view is bound to, say), and have no actions.

**Actions** (client API 3.5): a right click on each code opens the actions of that entity, and
an arrow after the last code opens the same menu. ``actions``: the context, by default
:data:`ENTITY_PATH_CONTEXT` (``manage.entity_path``, shared by every app: an action listing it
appears on every entity path); a context of the page's own, with ``also=`` contexts after it
(``also=[(ENTITY_PATH_CONTEXT, None)]``: ``None`` takes each code's entity); or ``None``: no
menu. Markers: ``<marker>-actions`` (the arrow); the menus' items ``action-menu-<id>``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from nicegui import run, ui
from tgzr.libs.nice.controls.path_crumbs import Crumb, PathCrumbs
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import PATH_SEPARATOR, EntityRef, EntityRow

__all__ = ["ENTITY_PATH_CONTEXT", "EntityPath"]

ENTITY_PATH_CONTEXT = "manage.entity_path"  # declared by the Manage app (the client's own)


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
        actions: str | None = ENTITY_PATH_CONTEXT,
        also: Sequence[tuple[str, Any]] = (),
    ) -> None:
        self._session = session
        self._entity_pick = on_pick
        self._refs: dict[str, EntityRef] = {}
        self._actions = actions
        self._also = tuple(also)
        self._marker = marker
        ids = [r.id for r in chain]
        above = set(ids[: ids.index(top)]) if top in ids else set()
        crumbs = []
        for i, row in enumerate(chain):
            self._refs[row.id] = EntityRef.from_path(chain[: i + 1])
            crumbs.append(Crumb(row.id, row.code, detail=row.name, enabled=row.id not in above))
        super().__init__(
            crumbs,
            children=self._children,
            on_pick=self._picked,
            marker=marker,
            section=self._section if actions is not None else None,
        )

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

    def _section(self, i: int, crumb: Crumb, element: ui.element) -> None:
        """The entity's actions: a right click on its code; after the last code, an arrow too."""
        from tgzr.edge.nice_client.actions import ActionContextMenu, ActionMenu

        assert self._actions is not None
        ref = self._refs[crumb.id]
        also = [(context, ref if item is None else item) for context, item in self._also]
        with element:
            ActionContextMenu(self._actions, item=ref, also=also)
        if i == len(self.path) - 1:
            arrow = ui.button(icon="arrow_drop_down").props("flat dense round size=sm").classes("min-h-0")
            arrow.tooltip("Actions").mark(f"{self._marker}-actions")
            with arrow:
                ActionMenu(self._actions, item=ref, also=also)

    def _picked(self, crumb: Crumb) -> Any:
        return self._entity_pick(self._refs[crumb.id])
