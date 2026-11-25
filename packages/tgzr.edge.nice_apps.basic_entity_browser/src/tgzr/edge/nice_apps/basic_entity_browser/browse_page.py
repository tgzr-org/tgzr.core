"""The Browse page: the entities in columns (a column view), a top bar with
the display options, the selected entity's path and a search field, and a
details pane.

Every org call goes through ``runtime.fetch``: not signed in, the org down or
a refusal show on the page (in the messages row). The org filters every row by
read access, so the columns list what the user can read.
"""

from __future__ import annotations

import asyncio
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.basic_entity_browser.app import app, current_settings, save_settings, state
from tgzr.edge.nice_apps.basic_entity_browser.model import Columns, code_path, container_types, label, visible
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.contract.builtins import entities

LABELS = {"name": "Name", "code": "Code", "both": "Code and name"}
MIN_WIDTH = 120

# The details pane looks like the drawers (the theme's class ``tgzr-drawer``), with a
# shadow on its left, over the columns.
#
# The page fills the window below the header, without a vertical scrollbar, and the
# pane touches the right drawer: while the page is shown (``:has(.beb-page)``), the
# shell's containers lose their right and bottom padding and pass their height down.
# The q-page's min-height already leaves out the header (shown or not); ``height: 1px``
# makes that height definite for the children. Scoped with :has, nothing sticks to the
# shell when another app's page is shown in the same window.
CSS = """
.beb-pane { box-shadow: -4px 0 10px -4px rgba(0, 0, 0, 0.35); }
.body--dark .beb-pane { box-shadow: -4px 0 10px -4px rgba(0, 0, 0, 0.8); }
.q-page:has(.beb-page) { display: flex; flex-direction: column; height: 1px; }
.q-page:has(.beb-page) > .nicegui-content,
.nicegui-column:has(> .nicegui-sub-pages > .beb-page) {
  flex: 1 1 0; min-height: 0; flex-wrap: nowrap; padding-right: 0; padding-bottom: 0;
}
.nicegui-sub-pages:has(> .beb-page) { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
"""
# Drag a column's right edge: the width follows the mouse, then goes to the server.
RESIZE = """(e) => {
  e.preventDefault();
  const col = e.target.closest('.beb-col'), x0 = e.clientX, w0 = col.offsetWidth;
  const move = (m) => { col.style.width = Math.max(MIN_WIDTH, w0 + m.clientX - x0) + 'px'; };
  const up = () => {
    document.removeEventListener('mousemove', move);
    document.removeEventListener('mouseup', up);
    emit(col.offsetWidth);
  };
  document.addEventListener('mousemove', move);
  document.addEventListener('mouseup', up);
}""".replace("MIN_WIDTH", str(MIN_WIDTH))


@app.page("/", title="Browse")
async def browse_page() -> None:
    rt = app.context.runtime
    session = rt.require_session()
    # Handlers run in the slot of the element clicked, which a render deletes:
    # JavaScript goes through the page's client.
    client = ui.context.client
    cols = Columns()
    types: dict[str, Any] = {}
    containers: set[str] = set()
    opts = current_settings()
    seen = state.revision
    widths: list[int] = []  # per open column, once resized; the others use the default width

    async def fetch(query: Any, params: dict[str, Any]) -> tuple[bool, Any]:
        with messages:
            return await rt.fetch(session.q, query, params)

    async def children(parent_id: str | None) -> tuple[bool, list[Any]]:
        ok, rows = await fetch(entities.children, {"parent_id": parent_id, "include_archived": opts.show_archived})
        return ok, rows or []

    def is_container(row: Any) -> bool:
        return row.type in containers

    # -- actions ----------------------------------------------------------------------

    async def select(level: int, row: Any) -> None:
        current = cols.selected
        if current is not None and current.id == row.id:  # the current entity again: show or hide its details
            await set_option(show_details=not opts.show_details)
            return
        messages.clear()
        kids = None
        if is_container(row):
            ok, kids = await children(row.id)
            if not ok:
                return
        cols.select(level, row, kids)
        render(scroll=kids is not None)

    def back_to(level: int) -> None:
        cols.back_to(level)
        render()

    async def open_chain(row: Any) -> None:
        """Open the columns down to a search result."""
        messages.clear()
        results.clear()
        results.set_visibility(False)
        ok, chain = await fetch(entities.path, {"id": row.id})
        if ok and chain:
            await open_path(chain)

    async def open_path(chain: list[Any], scroll: bool = True) -> bool:
        """Open the columns down to ``chain[-1]`` (``entities.path``, root first)."""
        # The first readable entity is a root, or sits below an ancestor the user cannot read.
        first = chain[0]
        if first.parent_id is None:
            ok, top = await children(None)
            if not ok:
                return False
        else:
            top = [first]
        levels = [top]
        for parent in chain[:-1]:
            ok, rows = await children(parent.id)
            if not ok:
                return False
            levels.append(rows)
        if is_container(chain[-1]):
            ok, rows = await children(chain[-1].id)
            if not ok:
                return False
            levels.append(rows)
        cols.from_chain(chain, levels)
        render(scroll=scroll)
        return True

    async def refresh() -> None:
        """Fetch every open column again; keep the selections that still exist."""
        messages.clear()
        level = 0
        while level < len(cols.columns):
            column = cols.columns[level]
            if column.parent is None:
                ok, rows = await children(None)
            elif level == 0:  # below an unreadable ancestor: the entity alone
                ok, row = await fetch(entities.get_entity, {"id": column.parent.id})
                rows = [row] if ok else []
            else:
                ok, rows = await children(column.parent.id)
            if not ok:
                break
            if not cols.replace_rows(level, rows):
                break
            level += 1
        render()

    async def search() -> None:
        messages.clear()
        results.clear()
        text = (search_box.value or "").strip()
        if not text:
            results.set_visibility(False)
            return
        ok, rows = await fetch(entities.search, {"text": text, "limit": opts.search_limit})
        if not ok:
            return
        rows = visible(rows, opts.show_archived)
        paths = await asyncio.gather(*(fetch(entities.path, {"id": r.id}) for r in rows))
        results.set_visibility(True)
        with results:
            with ui.row().classes("w-full items-center"):
                ui.label(f"{len(rows)} found" if rows else "Nothing found").classes("opacity-70").mark(
                    "beb-search-count"
                )
                ui.space()
                ui.button(icon="close", on_click=lambda: results.set_visibility(False)).props("flat dense round")
            for row, (ok, chain) in zip(rows, paths, strict=True):
                text = code_path(chain) if ok and chain else row.code
                with (
                    ui.item(on_click=lambda _e=None, row=row: open_chain(row))
                    .props("dense clickable")
                    .mark(f"beb-result-{row.code}")
                ):
                    with ui.item_section().props("avatar"):
                        ui.icon(type_icon(row))
                    with ui.item_section():
                        ui.item_label(label(row, opts.label))
                        ui.item_label(text).props("caption")

    async def set_option(**changes: Any) -> None:
        nonlocal opts, seen
        before = opts
        opts = save_settings(**changes)
        seen = state.revision
        await apply(before)

    async def apply(before: Any) -> None:
        if opts.show_archived != before.show_archived:
            await refresh()  # the columns change: archived rows come or go
        else:
            render()
        options.refresh()

    def follow() -> None:  # changed from the Settings page, or on another machine
        nonlocal opts, seen
        if state.revision != seen:
            seen = state.revision
            before, opts = opts, current_settings()
            asyncio.ensure_future(apply(before))

    async def open_context() -> bool:
        entity = app.context.entity
        if entity is None:
            return False
        try:
            chain = await run.io_bound(session.q, entities.path, {"id": entity.id})
        except Exception:  # noqa: BLE001 - gone, or no longer readable: the roots (the next call says if the org is down)
            return False
        # Not scrolled yet: the page is not in the browser (a timer scrolls it once it is).
        return bool(chain) and await open_path(chain, scroll=False)

    # -- pieces -----------------------------------------------------------------------

    def type_icon(row: Any) -> str:
        t = types.get(row.type)
        return (t.icon if t is not None and t.icon else None) or "label"

    def use_as_context(path: list[Any]) -> None:
        ref = EntityRef.from_row(path[-1], code_path(path))
        app.context.set_entity(ref)
        ui.notify(f"Context: {ref.label}")

    @ui.refreshable
    def options() -> None:
        ui.button(
            icon="inventory_2",
            on_click=lambda: set_option(show_archived=not opts.show_archived),
        ).props("flat dense round" + ("" if opts.show_archived else " color=grey")).tooltip(
            "Hide archived entities" if opts.show_archived else "Show archived entities"
        ).mark("beb-opt-archived")
        ui.select(LABELS, value=opts.label, on_change=lambda e: set_option(label=e.value)).props(
            "dense options-dense"
        ).classes("w-36").mark("beb-opt-label")
        ui.button(
            icon="vertical_split",
            on_click=lambda: set_option(show_details=not opts.show_details),
        ).props("flat dense round" + ("" if opts.show_details else " color=grey")).tooltip(
            "Details pane (or click the selected entity again)"
        ).mark("beb-opt-details")

    @ui.refreshable
    def crumbs() -> None:
        path = cols.path
        ui.button("Org", on_click=lambda: back_to(-1)).props("flat dense no-caps").mark("beb-crumb-root")
        for i, row in enumerate(path):
            ui.label("/").classes("opacity-50")
            ui.button(label(row, opts.label), on_click=lambda _e=None, i=i: back_to(i)).props(
                "flat dense no-caps"
            ).mark(f"beb-crumb-{row.code}")

    def resized(level: int, width: Any) -> None:
        if level < len(widths) and isinstance(width, int | float):
            widths[level] = max(MIN_WIDTH, int(width))

    @ui.refreshable
    def columns() -> None:
        # Columns that stay open keep their width; new ones start at the default.
        del widths[len(cols.columns) :]
        widths.extend([opts.column_width] * (len(cols.columns) - len(widths)))
        for level, column in enumerate(cols.columns):
            rows = visible(column.rows, opts.show_archived)
            with (
                ui.element("div")
                .classes("beb-col relative shrink-0 h-full border-r border-gray-500/30")
                .style(f"width: {widths[level]}px")
                .mark(f"beb-column-{level}")
            ):
                ui.element("div").classes("absolute top-0 right-0 h-full w-1.5 cursor-col-resize z-10").on(
                    "mousedown", lambda e, level=level: resized(level, e.args), js_handler=RESIZE
                ).mark(f"beb-resize-{level}")
                content = ui.column().classes("w-full h-full overflow-y-auto gap-0")
            with content:
                if not rows:
                    ui.label("Nothing here").classes("opacity-50 p-3").mark(f"beb-empty-{level}")
                with ui.list().props("dense").classes("w-full"):
                    for row in rows:
                        chosen = row.id == column.selected
                        with (
                            ui.item(on_click=lambda _e=None, level=level, row=row: select(level, row))
                            .props("clickable" + (" active" if chosen else ""))
                            .classes("bg-primary/20" if chosen else "")
                            .mark(f"beb-item-{row.code}")
                        ):
                            with ui.item_section().props("avatar").classes("min-w-0"):
                                ui.icon(type_icon(row))
                            with ui.item_section():
                                ui.item_label(label(row, opts.label)).classes(
                                    "truncate" + (" opacity-50 italic" if row.archived else "")
                                )
                            if is_container(row):
                                with ui.item_section().props("side"):
                                    ui.icon("chevron_right")

    @ui.refreshable
    def details() -> None:
        if not opts.show_details:
            return
        path = cols.path
        with (
            ui.column()
            .classes("beb-pane tgzr-drawer relative z-[1] w-80 shrink-0 h-full overflow-y-auto p-3 gap-2")
            .mark("beb-details")
        ):
            if not path:
                ui.label("Select an entity to see its details.").classes("opacity-60")
                return
            row = path[-1]
            t = types.get(row.type)
            with ui.row().classes("items-center gap-2"):
                ui.icon(type_icon(row)).classes("text-2xl")
                ui.label(row.name or row.code).classes("text-xl").mark("beb-details-title")
            facts = [
                ("Code", row.code),
                ("Type", t.title if t is not None and t.title else row.type),
                ("Status", row.status or "—"),
                ("Path", code_path(path)),
            ]
            if row.archived:
                facts.append(("Archived", "yes"))
            with ui.grid(columns="auto 1fr").classes("gap-x-3 gap-y-1"):
                for key, value in facts:
                    ui.label(key).classes("opacity-60")
                    ui.label(str(value)).classes("break-all").mark(f"beb-fact-{key.lower()}")
                ui.label("ID").classes("opacity-60")
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.label(row.id).classes("text-xs break-all").mark("beb-fact-id")
                    ui.button(
                        icon="content_copy", on_click=lambda: (ui.clipboard.write(row.id), ui.notify("ID copied"))
                    ).props("flat dense round size=sm").tooltip("Copy the ID")
            ui.label("Attributes").classes("text-lg mt-2")
            if not row.attributes:
                ui.label("None").classes("opacity-60").mark("beb-no-attributes")
            else:
                props = (t.attributes_schema or {}).get("properties", {}) if t is not None else {}
                with ui.grid(columns="auto 1fr").classes("gap-x-3 gap-y-1").mark("beb-attributes"):
                    for key, value in sorted(row.attributes.items()):
                        title = props.get(key, {}).get("title") if isinstance(props.get(key), dict) else None
                        ui.label(title or key).classes("opacity-60")
                        ui.label(str(value)).classes("break-all").mark(f"beb-attr-{key}")
            ui.button("Use as context", icon="my_location", on_click=lambda: use_as_context(path)).props(
                "outline"
            ).classes("mt-2").mark("beb-use-context")

    def render(scroll: bool = False) -> None:
        """Rebuild the path, the columns and the pane. Rebuilding the columns resets
        the horizontal scroll: it goes back to the right end, where the selected
        entity's column is (smoothly when ``scroll``: a new column)."""
        crumbs.refresh()
        columns.refresh()
        details.refresh()
        scroll_to_end(smooth=scroll)

    def scroll_to_end(smooth: bool = True) -> None:
        if len(cols.columns) > 1:
            behavior = "smooth" if smooth else "instant"
            client.run_javascript(
                f"const e = getHtmlElement({scroller.id});"
                f" if (e) requestAnimationFrame(() => e.scrollTo({{left: e.scrollWidth, behavior: '{behavior}'}}));"
            )

    # -- layout -----------------------------------------------------------------------

    ui.add_css(CSS)

    with ui.column().classes("beb-page w-full flex-1 min-h-0 gap-2 no-wrap"):
        # The toolbar: the current path, the search (centered: both sides share the room
        # left equally), the tools.
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            with ui.row().classes("items-center gap-1 flex-1 basis-0 min-w-0 no-wrap overflow-hidden").mark("beb-path"):
                crumbs()
            search_box = (
                ui.input(placeholder="Search code or name")
                .props("dense outlined rounded clearable")  # a capsule
                .classes("w-72 shrink")
                .mark("beb-search")
            )
            with search_box.add_slot("prepend"):
                ui.icon("search")
            with ui.row().classes("items-center justify-end gap-1 flex-1 basis-0 min-w-fit no-wrap"):
                options()
                ui.button(icon="refresh", on_click=refresh).props("flat dense round").tooltip("Refresh").mark(
                    "beb-refresh"
                )
        messages = ui.column().classes("w-full gap-1")
        results = ui.card().classes("w-full max-h-72 overflow-y-auto gap-0").mark("beb-results")
        results.set_visibility(False)
        with ui.row().classes("w-full flex-1 min-h-0 gap-0 no-wrap"):
            scroller = ui.row().classes("h-full flex-1 min-w-0 gap-0 no-wrap overflow-x-auto").mark("beb-columns")
            with scroller:
                columns()
            details()

    search_box.on("keydown.enter", search)

    ok, rows = await fetch(entities.entity_types, {})
    if ok:
        types = {t.name: t for t in rows}
        containers = container_types(rows)
    # Open on the client's current context, when there is one the user can still read.
    if not (await open_context()):
        ok, rows = await children(None)
        if ok:
            cols.open_roots(rows)
        render()
    ui.timer(0, scroll_to_end, once=True)
    ui.timer(1.0, follow)
