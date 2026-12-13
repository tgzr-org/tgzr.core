"""A path to walk: each section goes up to it, each ``/`` lists the children of the section
before it (the next one's siblings; the last ``/``: what is below the path).

::

    from tgzr.libs.nice.controls.path_crumbs import Crumb, PathCrumbs

    async def children(crumb: Crumb) -> list[Crumb]:
        return [Crumb("px/ep01", "EP01", detail="Episode 1")]

    PathCrumbs([Crumb("px", "PX"), Crumb("px/ep01", "EP01")], children=children, on_pick=go)

``on_pick`` gets the :class:`Crumb` chosen: a section of the path (not the last one, where the
path already is) or one listed under a ``/``. A crumb with ``enabled=False`` shows but is not
picked, nor are its children listed (above where the path may go). ``children`` is asked each
time a ``/`` opens. ``section(i, crumb, element)`` runs right after each section's element is
built, in the path's row (``with element:`` puts a right-click menu on it; what it adds
directly follows the section). A disabled section gets none. The TGZR client gives
one over the org's entities (``tgzr.edge.nice_client.entity_path``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from nicegui import ui

__all__ = ["Children", "Crumb", "PathCrumbs", "Section"]


@dataclass(frozen=True)
class Crumb:
    id: str
    label: str  # what the path shows (a code)
    detail: str = ""  # a second line in the ``/`` list (a name)
    enabled: bool = True


Children = Callable[[Crumb], Awaitable[Sequence[Crumb]]]
Section = Callable[[int, Crumb, ui.element], Any]


class PathCrumbs(ui.row):
    """The path's sections as buttons, a ``/`` after each listing its children.

    Markers: ``<marker>-crumb-<i>`` (the sections, root first), ``<marker>-under-<i>`` (the
    ``/`` after section ``i``), ``<marker>-child-<label>`` (the listed ones),
    ``<marker>-no-child``.
    """

    def __init__(
        self,
        path: Sequence[Crumb],
        *,
        children: Children | None,
        on_pick: Callable[[Crumb], Any],
        marker: str = "path",
        section: Section | None = None,
    ) -> None:
        super().__init__(wrap=False)
        self.classes("items-center gap-0")
        self.path = list(path)
        self._children = children
        self._on_pick = on_pick
        self._marker = marker
        with self:
            for i, crumb in enumerate(self.path):
                if i:
                    self._under(i - 1)
                if i == len(self.path) - 1:  # where the path is
                    label = ui.label(crumb.label).classes("font-medium px-1").mark(f"{marker}-crumb-{i}")
                    if section is not None:
                        section(i, crumb, label)
                    continue
                button = ui.button(crumb.label, on_click=partial(self._pick, crumb))
                button.props("flat dense no-caps").classes("px-1 min-h-0").mark(f"{marker}-crumb-{i}")
                if not crumb.enabled:
                    button.disable()
                elif section is not None:  # a disabled section stays inert (above where the path may go)
                    section(i, crumb, button)
            if children is not None and self.path:
                self._under(len(self.path) - 1)

    def _under(self, i: int) -> None:
        """The ``/`` after section ``i``: lists that section's children (the next one's siblings)."""
        crumb = self.path[i]
        if self._children is None:
            ui.label("/").classes("opacity-50 px-1")
            return
        button = ui.button("/").props("flat dense no-caps").classes("px-1 min-h-0").mark(f"{self._marker}-under-{i}")
        with button:
            menu = ui.menu().props("no-parent-event")
        button.on_click(partial(self._open, crumb, menu))
        if not crumb.enabled:  # its children are above where the path may go too
            button.disable()

    async def _pick(self, crumb: Crumb) -> None:
        result = self._on_pick(crumb)
        if isinstance(result, Awaitable):
            await result

    async def _open(self, crumb: Crumb, menu: ui.menu) -> None:
        assert self._children is not None
        found = await self._children(crumb)
        menu.clear()
        with menu:
            for child in found:
                with ui.item(on_click=partial(self._chosen, child, menu)).mark(f"{self._marker}-child-{child.label}"):
                    with ui.item_section():
                        ui.item_label(child.detail or child.label)
                        if child.detail and child.detail != child.label:
                            ui.item_label(child.label).props("caption")
            if not found:
                with ui.item().mark(f"{self._marker}-no-child"):
                    ui.item_label("Nothing below").classes("opacity-60")
        menu.open()

    async def _chosen(self, crumb: Crumb, menu: ui.menu) -> None:
        menu.close()
        await self._pick(crumb)
