"""The Browse page: the entities in columns (a column view), a top bar with
the display options, the selected entity's path and a search field, and a
details pane, where the status is edited in place (from its type's status scheme when it
has one, V3-D75).

Every org call goes through ``runtime.fetch``: not signed in, the org down or
a refusal show on the page (in the messages row). The org filters every row by
read access, so the columns list what the user can read.
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

from nicegui import background_tasks, run, ui
from nicegui.events import KeyEventArguments
from tgzr.edge.nice_apps.entity_browser.app import (
    app,
    current_preferences,
    detail_pane,
    entity_menu,
    save_preferences,
    state,
)
from tgzr.edge.nice_apps.entity_browser.model import (
    Columns,
    SearchPage,
    code_path,
    container_types,
    label,
    visible,
)
from tgzr.edge.nice_client.actions import ActionBar, ActionContextMenu, has_candidates
from tgzr.edge.nice_client.address import push_address
from tgzr.edge.nice_client.context import EntityRef
from tgzr.libs.nice.controls.inline_edit import InlineEdit
from tgzr.libs.nice.layout.resize_handle import resize_handle
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.modules.status import contract as status_contract

MIN_WIDTH = 120

# The details pane looks like the drawers (the theme's class ``tgzr-drawer``), with a
# shadow on its left, over the columns.
#
# The page fills the window below the header, without a vertical scrollbar, and the
# pane touches the right drawer: while the page is shown (``:has(.eb-page)``), the
# shell's containers lose their right and bottom padding and pass their height down.
# The q-page's min-height already leaves out the header (shown or not); ``height: 1px``
# makes that height definite for the children. Scoped with :has, nothing sticks to the
# shell when another app's page is shown in the same window.
CSS = """
.eb-pane { box-shadow: -4px 0 10px -4px rgba(0, 0, 0, 0.35); }
.body--dark .eb-pane { box-shadow: -4px 0 10px -4px rgba(0, 0, 0, 0.8); }
.q-page:has(.eb-page) { display: flex; flex-direction: column; height: 1px; }
.q-page:has(.eb-page) > .nicegui-content,
.nicegui-column:has(> .nicegui-sub-pages > .eb-page) {
  flex: 1 1 0; min-height: 0; flex-wrap: nowrap; padding-right: 0; padding-bottom: 0;
}
.nicegui-sub-pages:has(> .eb-page) { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
"""


@app.page("/", title="Browse")
async def browse_page(entity: str | None = None) -> None:
    """``?entity=<id>``: open on that entity (the Show in Entity Browser action); ``?entity=``
    (empty): on the org's roots; absent: on the client's context. Each selection goes to the
    address (Back returns to the previous one)."""
    rt = app.context.runtime
    session = rt.require_session()
    # Handlers run in the slot of the element clicked, which a render deletes:
    # JavaScript goes through the page's client.
    client = ui.context.client
    cols = Columns()
    types: dict[str, Any] = {}
    containers: set[str] = set()
    opts = current_preferences()
    seen = state.revision
    first = {"render": True}  # the address the page opened with is replaced, not pushed
    widths: list[int] = []  # per open column, once resized; the others use the default width
    search_type: str | None = None  # the search's type filter (this page only)
    found: SearchPage | None = None  # the results shown; None: the results pane is closed
    # What each entity's status may be, by id (only those whose type has a status scheme):
    # the selected one always, the rows shown when their icons take the status color. Read
    # after the page is drawn (it never waits for them), then painted in place: the icons
    # (their color) and the pane's status row, nothing else is drawn again.
    statuses: dict[str, Any] = {}
    asked: set[str] = set()  # read, or being read, since the last refresh
    icons: dict[str, list[tuple[Any, Any]]] = {}  # entity id -> (icon, row) drawn
    typed = {"statuses": False}  # the org has the status module (read once, below)
    editing: dict[str, InlineEdit | None] = {"status": None}  # the pane's status row

    async def fetch(query: Any, params: dict[str, Any]) -> tuple[bool, Any]:
        with messages:
            return await rt.fetch(session.q, query, params)

    async def children(parent_id: str | None) -> tuple[bool, list[Any]]:
        ok, rows = await fetch(entities.children, {"parent_id": parent_id, "include_archived": opts.show_archived})
        return ok, rows or []

    async def learn(rows: list[Any]) -> None:
        """Read what these entities' statuses may be (V3-D75); a failure only loses the colors."""
        if not typed["statuses"] or not rows:
            return
        ids = [r.id for r in rows]
        for start in range(0, len(ids), status_contract.MAX_ENTITIES):
            chunk = ids[start : start + status_contract.MAX_ENTITIES]
            try:
                found = await run.io_bound(session.q, status_contract.choices, {"entity_ids": chunk}) or []
            except Exception:  # noqa: BLE001 - colors only: the next org call says if the org is down
                return
            for choices in found:
                if choices.scheme is None:
                    statuses.pop(choices.entity_id, None)
                else:
                    statuses[choices.entity_id] = choices

    def status_of(row: Any) -> Any | None:
        """The row's status in its scheme (a ``StatusDef``), or None: no scheme, or not in it."""
        choices = statuses.get(row.id)
        return choices.find(row.status) if choices is not None else None

    def icon_color(row: Any) -> str | None:
        found = status_of(row) if opts.status_color_icons else None
        return found.color if found is not None else None

    def status_icon(row: Any) -> ui.icon:
        """The row's type icon, in its status color when asked; painted again when its
        status choices come."""
        icon = ui.icon(type_icon(row), color=icon_color(row))
        icons.setdefault(row.id, []).append((icon, row))
        return icon

    def look_up_later() -> None:
        """Read, without waiting, the status choices not read yet: the selected entity's, and
        every row's shown when the icons take the status color."""
        if not typed["statuses"]:
            return
        rows = [cols.selected] if cols.selected is not None else []
        if opts.status_color_icons:
            rows += [r for c in cols.columns for r in visible(c.rows, opts.show_archived)]
            rows += [r for r, _chain in (found.found if found is not None else [])]
        new = list({r.id: r for r in rows if r.id not in asked}.values())
        if new:
            asked.update(r.id for r in new)
            background_tasks.create(paint_after(new), name="entity_browser statuses")

    async def paint_after(rows: list[Any]) -> None:
        await learn(rows)
        ids = {r.id for r in rows}
        for entity_id in ids:
            drawn = [(icon, row) for icon, row in icons.get(entity_id, []) if not icon.is_deleted]
            icons[entity_id] = drawn  # those drawn again since are gone
            for icon, row in drawn:
                icon.set_text_color(icon_color(row))
        selected = cols.selected
        edit = editing["status"]
        if edit is not None and not edit.is_deleted and edit.state != "shown":
            return  # being edited: its choices were read when the edit started
        if selected is not None and selected.id in ids:
            status_row.refresh()  # its last row: still the selected one, or drawn again since

    def is_container(row: Any) -> bool:
        return row.type in containers

    # -- actions ----------------------------------------------------------------------

    async def again(row: Any) -> bool:
        """The selected entity clicked again (in a column or the results): show or hide its details."""
        current = cols.selected
        if current is None or current.id != row.id:
            return False
        await set_option(show_details=not opts.show_details)
        return True

    async def select(level: int, row: Any) -> None:
        if await again(row):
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

    async def pick(row: Any, chain: list[Any] | None) -> None:
        """A search result clicked: open the columns down to it (the results stay)."""
        if await again(row):
            return
        messages.clear()
        if not chain:
            ok, chain = await fetch(entities.path, {"id": row.id})
            if not ok or not chain:
                return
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
        asked.clear()  # read again (a scheme set or changed meanwhile); the colors stay till then
        render()

    def scope() -> Any | None:
        """The entity a new search looks under: the selected one, when the option is on."""
        return cols.selected if opts.search_under_selected else None

    async def search() -> None:
        """Enter in the search field: a new search, first page."""
        text = (search_box.value or "").strip()
        if not text:
            close_results()
            return
        await run_search(text, scope(), search_type, 0)

    async def search_again() -> None:
        """The scope or the type changed: search again, when the results are shown."""
        if found is not None:
            await run_search(found.text, scope(), search_type, 0)

    async def turn_page(step: int) -> None:
        if found is not None:
            await run_search(found.text, found.under, found.type, found.page + step)

    async def run_search(text: str, under: Any | None, type_: str | None, page: int) -> None:
        nonlocal found
        messages.clear()
        per_page = opts.search_limit
        params: dict[str, Any] = {"text": text, "limit": per_page + 1, "offset": page * per_page}
        if type_:
            params["type"] = type_
        if under is not None:
            params["under"] = under.id
        ok, rows = await fetch(entities.search, params)
        if not ok:
            return
        # The extra row only says that a next page exists.
        more, rows = len(rows) > per_page, rows[:per_page]
        if page and found is not None and found.found and rows and rows[0].id == found.found[0][0].id:
            # An org up to 0.311 ignores the offset: the same page again, so no more pages.
            found.more = False
            results_pane.refresh()
            return
        rows = visible(rows, opts.show_archived)
        paths = await asyncio.gather(*(fetch(entities.path, {"id": r.id}) for r in rows))
        found_rows: list[tuple[Any, list[Any] | None]] = []
        for row, (ok, chain) in zip(rows, paths, strict=True):
            chain = chain if ok and chain else None
            # An org up to 0.311 ignores ``under``: keep only its descendants.
            if under is not None and chain is not None and all(r.id != under.id for r in chain[:-1]):
                continue
            found_rows.append((row, chain))
        found = SearchPage(text, under, type_, page, per_page, found_rows, more)
        results_pane.refresh()
        look_up_later()

    def close_results() -> None:
        nonlocal found
        if found is not None:
            found = None
            results_pane.refresh()

    async def set_search_type(name: str | None) -> None:
        nonlocal search_type
        search_type = name
        search_tools.refresh()
        await search_again()

    async def toggle_search_under() -> None:
        await set_option(search_under_selected=not opts.search_under_selected)
        await search_again()

    async def set_option(**changes: Any) -> None:
        nonlocal opts, seen
        before = opts
        opts = save_preferences(**changes)
        seen = state.revision
        await apply(before)

    async def apply(before: Any) -> None:
        if opts.show_archived != before.show_archived:
            await refresh()  # the columns change: archived rows come or go
        else:
            render()
        options.refresh()
        search_tools.refresh()

    def follow() -> None:  # changed from the Preferences page, or on another machine
        nonlocal opts, seen
        if state.revision != seen:
            seen = state.revision
            before, opts = opts, current_preferences()
            asyncio.ensure_future(apply(before))

    async def open_context() -> bool:
        """Open on ``?entity=``, else on the client's context (``?entity=`` empty: the roots)."""
        if entity == "":
            return False
        entity_id = entity or (app.context.entity.id if app.context.entity is not None else None)
        if entity_id is None:
            return False
        try:
            chain = await run.io_bound(session.q, entities.path, {"id": entity_id})
        except Exception:  # noqa: BLE001 - gone, or no longer readable: the roots (the next call says if the org is down)
            return False
        # Not scrolled yet: the page is not in the browser (a timer scrolls it once it is).
        return bool(chain) and await open_path(chain, scroll=False)

    # -- pieces -----------------------------------------------------------------------

    def type_icon(row: Any) -> str:
        t = types.get(row.type)
        return (t.icon if t is not None and t.icon else None) or "label"

    @ui.refreshable
    def options() -> None:
        ui.button(
            icon="inventory_2",
            on_click=lambda: set_option(show_archived=not opts.show_archived),
        ).props("flat dense round" + ("" if opts.show_archived else " color=grey")).tooltip(
            "Hide archived entities" if opts.show_archived else "Show archived entities"
        ).mark("eb-opt-archived")
        ui.button(
            icon="vertical_split",
            on_click=lambda: set_option(show_details=not opts.show_details),
        ).props("flat dense round" + ("" if opts.show_details else " color=grey")).tooltip(
            "Details pane (or click the selected entity again)"
        ).mark("eb-opt-details")

    @ui.refreshable
    def crumbs() -> None:
        path = cols.path
        ui.button("Org", on_click=lambda: back_to(-1)).props("flat dense no-caps").mark("eb-crumb-root")
        for i, row in enumerate(path):
            ui.label("/").classes("opacity-50")
            ui.button(label(row, opts.label), on_click=lambda _e=None, i=i: back_to(i)).props(
                "flat dense no-caps"
            ).mark(f"eb-crumb-{row.code}")

    def resized(level: int, width: int) -> None:
        if level < len(widths):
            widths[level] = width

    @ui.refreshable
    def columns() -> None:
        menus = has_candidates(entity_menu)  # per-row menus only when an action may apply
        # Columns that stay open keep their width; new ones start at the default.
        del widths[len(cols.columns) :]
        widths.extend([opts.column_width] * (len(cols.columns) - len(widths)))
        for level, column in enumerate(cols.columns):
            rows = visible(column.rows, opts.show_archived)
            with (
                ui.element("div")
                .classes("eb-col relative shrink-0 h-full border-r border-gray-500/30")
                .style(f"width: {widths[level]}px")
                .mark(f"eb-column-{level}")
            ):
                # Drag the column's right edge: the width follows the mouse, then goes to the server.
                resize_handle(lambda w, level=level: resized(level, w), target=".eb-col", min_width=MIN_WIDTH).mark(
                    f"eb-resize-{level}"
                )
                content = ui.column().classes("w-full h-full overflow-y-auto gap-0")
            with content:
                if not rows:
                    ui.label("Nothing here").classes("opacity-50 p-3").mark(f"eb-empty-{level}")
                with ui.list().props("dense").classes("w-full"):
                    for row in rows:
                        chosen = row.id == column.selected
                        with (
                            ui.item(on_click=lambda _e=None, level=level, row=row: select(level, row))
                            .props("clickable" + (" active" if chosen else ""))
                            .classes("bg-primary/20" if chosen else "")
                            .mark(f"eb-item-{row.code}")
                        ):
                            with ui.item_section().props("avatar").classes("min-w-0"):
                                status_icon(row).mark(f"eb-icon-{row.code}")
                            with ui.item_section():
                                ui.item_label(label(row, opts.label)).classes(
                                    "truncate" + (" opacity-50 italic" if row.archived else "")
                                )
                            if is_container(row):
                                with ui.item_section().props("side"):
                                    ui.icon("chevron_right")
                            if menus:
                                ref = EntityRef.from_row(row, code_path([*cols.path[:level], row]))
                                ActionContextMenu(entity_menu, item=ref)

    @ui.refreshable
    def search_tools() -> None:
        """In the search field: the scope (under the selected entity) and the type filter."""
        under = opts.search_under_selected
        ui.button(icon="account_tree", on_click=toggle_search_under).props(
            "flat dense round" + ("" if under else " color=grey")
        ).tooltip(
            "Searching under the selected entity (click: everywhere)"
            if under
            else "Searching everywhere (click: under the selected entity)"
        ).mark("eb-opt-search-under")
        current = types.get(search_type) if search_type else None
        with (
            ui.button(icon="filter_list")
            .props("flat dense round" + ("" if search_type else " color=grey"))
            .tooltip(f"Only: {current.title or current.name}" if current else "Any type")
            .mark("eb-search-type")
        ):
            with ui.menu():
                ui.menu_item("Any type", on_click=lambda: set_search_type(None)).mark("eb-search-type-any")
                for t in sorted(types.values(), key=lambda t: t.title or t.name):
                    with (
                        ui.menu_item(on_click=lambda _e=None, name=t.name: set_search_type(name))
                        .classes("gap-2 items-center" + (" text-primary" if t.name == search_type else ""))
                        .mark(f"eb-search-type-{t.name}")
                    ):
                        ui.icon(t.icon or "label")
                        ui.label(t.title or t.name)
        search_box.props["placeholder"] = placeholder()

    def placeholder() -> str:
        under = scope()
        return f"Search under {label(under, opts.label)}" if under is not None else "Search code or name"

    @ui.refreshable
    def results_pane() -> None:
        if found is None:
            return
        with (
            ui.column().classes("w-full max-h-72 shrink-0 gap-0 no-wrap border-b border-gray-500/30").mark("eb-results")
        ):
            with ui.row().classes("w-full items-center gap-1 no-wrap px-2 py-1"):
                with ui.column().classes("gap-0 flex-1 min-w-0"):
                    ui.label(found.summary()).classes("opacity-70").mark("eb-search-count")
                    scope_text = []
                    if found.type:
                        t = types.get(found.type)
                        scope_text.append(t.title or t.name if t is not None else found.type)
                    if found.under is not None:
                        scope_text.append(f"under {label(found.under, opts.label)}")
                    if scope_text:
                        ui.label(", ".join(scope_text)).classes("text-xs opacity-60 truncate").mark("eb-search-scope")
                prev = ui.button(icon="chevron_left", on_click=lambda: turn_page(-1)).props("flat dense round")
                prev.tooltip("Previous page").mark("eb-results-prev").set_enabled(found.page > 0)
                nxt = ui.button(icon="chevron_right", on_click=lambda: turn_page(1)).props("flat dense round")
                nxt.tooltip("Next page").mark("eb-results-next").set_enabled(found.more)
                ui.button(icon="close", on_click=close_results).props("flat dense round").tooltip(
                    "Close (Escape)"
                ).mark("eb-results-close")
            selected = cols.selected
            with ui.list().props("dense").classes("w-full flex-1 min-h-0 overflow-y-auto"):
                for row, chain in found.found:
                    chosen = selected is not None and selected.id == row.id
                    with (
                        ui.item(on_click=lambda _e=None, row=row, chain=chain: pick(row, chain))
                        .props("clickable" + (" active" if chosen else ""))
                        .classes("bg-primary/20" if chosen else "")
                        .mark(f"eb-result-{row.code}")
                    ):
                        with ui.item_section().props("avatar").classes("min-w-0"):
                            status_icon(row)
                        with ui.item_section():
                            ui.item_label(label(row, opts.label)).classes(
                                "truncate" + (" opacity-50 italic" if row.archived else "")
                            )
                            ui.item_label(code_path(chain) if chain else row.code).props("caption").classes("truncate")

    def status_choices(row: Any) -> dict[str, tuple[str, str | None]] | None:
        """What the row's status may be, {code: (label, color)}, when its type has a scheme
        (V3-D75); None: any status, typed. A status outside the scheme is kept until changed."""
        choices = statuses.get(row.id)
        if choices is None:
            return None
        options: dict[str, tuple[str, str | None]] = {s.code: (s.label, s.color) for s in choices.statuses}
        if row.status and row.status not in options:
            options[row.status] = (f"{row.status} (not in the {choices.scheme} scheme)", None)
        return options

    async def fresh_choices(row: Any) -> dict[str, tuple[str, str | None]] | None:
        """Read again when an edit starts: the edit offers what the org takes now."""
        if typed["statuses"]:
            asked.add(row.id)
            await learn([row])
        return status_choices(row)

    async def save_status(row: Any, chosen: str) -> bool:
        """Write the status, read it back, then show it in place: the pane's status row and the
        icons (the rest of the page is not drawn again). False: refused, told."""
        try:
            done = await run.io_bound(session.c, entities.change_status, {"status": chosen}, aggregate_id=row.id)
            # read your write: the row the page keeps has the new status
            fresh = await run.io_bound(
                partial(session.q, entities.get_entity, {"id": row.id}, min_position=done.position)
            )
        except Exception as e:  # noqa: BLE001 - told: a refusal (not in the scheme, no permission), the org down
            with notices:  # the pane may be drawn again meanwhile
                ui.notify(f"Status not changed: {e}", type="negative", multi_line=True)
            return False
        cols.update_row(fresh)
        if found is not None:
            found.update_row(fresh)
        drawn = [(icon, fresh) for icon, _old in icons.get(fresh.id, []) if not icon.is_deleted]
        icons[fresh.id] = drawn
        for icon, _row in drawn:
            icon.set_text_color(icon_color(fresh))
        selected = cols.selected
        if selected is not None and selected.id == fresh.id:
            status_row.refresh(fresh)
        return True

    @ui.refreshable
    def status_row(row: Any) -> None:
        """The pane's status: its label and color once its scheme is read, edited in place."""
        editing["status"] = InlineEdit(
            row.status,
            choices=status_choices(row),
            fresh_choices=partial(fresh_choices, row),
            save=partial(save_status, row),
            hint="Click to change" if row.status else "Click to set",
            marker="eb-status",  # eb-status-edit, -text, -color, -select, -input, -pending
        )

    @ui.refreshable
    def details() -> None:
        if not opts.show_details:
            return
        path = cols.path
        with (
            ui.column()
            .classes("eb-pane tgzr-drawer relative z-[1] w-80 shrink-0 h-full overflow-y-auto p-3 gap-2")
            .mark("eb-details")
        ):
            if not path:
                ui.label("Select an entity to see its details.").classes("opacity-60")
                return
            row = path[-1]
            t = types.get(row.type)
            with ui.row().classes("items-center gap-2"):
                status_icon(row).classes("text-2xl")
                ui.label(row.name or row.code).classes("text-xl").mark("eb-details-title")
            facts = [
                ("Code", row.code),
                ("Type", t.title if t is not None and t.title else row.type),
                ("Path", code_path(path)),
            ]
            if row.archived:
                facts.append(("Archived", "yes"))
            with ui.grid(columns="auto 1fr").classes("gap-x-3 gap-y-1 items-center"):
                for key, value in facts[:2]:
                    ui.label(key).classes("opacity-60")
                    ui.label(str(value)).classes("break-all").mark(f"eb-fact-{key.lower()}")
                ui.label("Status").classes("opacity-60")
                status_row(row)
                for key, value in facts[2:]:
                    ui.label(key).classes("opacity-60")
                    ui.label(str(value)).classes("break-all").mark(f"eb-fact-{key.lower()}")
                ui.label("ID").classes("opacity-60")
                with ui.row().classes("items-center gap-1 no-wrap"):
                    ui.label(row.id).classes("text-xs break-all").mark("eb-fact-id")
                    ui.button(
                        icon="content_copy", on_click=lambda: (ui.clipboard.write(row.id), ui.notify("ID copied"))
                    ).props("flat dense round size=sm").tooltip("Copy the ID")
            ui.label("Attributes").classes("text-lg mt-2")
            if not row.attributes:
                ui.label("None").classes("opacity-60").mark("eb-no-attributes")
            else:
                props = (t.attributes_schema or {}).get("properties", {}) if t is not None else {}
                with ui.grid(columns="auto 1fr").classes("gap-x-3 gap-y-1").mark("eb-attributes"):
                    for key, value in sorted(row.attributes.items()):
                        title = props.get(key, {}).get("title") if isinstance(props.get(key), dict) else None
                        ui.label(title or key).classes("opacity-60")
                        ui.label(str(value)).classes("break-all").mark(f"eb-attr-{key}")
            ActionBar(detail_pane, item=EntityRef.from_row(row, code_path(path))).classes("mt-2").mark("eb-actions")

    def render(scroll: bool = False) -> None:
        """Rebuild the path, the columns and the pane. Rebuilding the columns resets
        the horizontal scroll: it goes back to the right end, where the selected
        entity's column is (smoothly when ``scroll``: a new column)."""
        selected = cols.selected
        # The first address replaces the one the page was opened with (Back skips it).
        push_address(app.url(f"/?entity={selected.id if selected else ''}"), replace=first["render"], client=client)
        first["render"] = False
        icons.clear()  # all drawn again below
        crumbs.refresh()
        columns.refresh()
        results_pane.refresh()  # the selected result follows the selection
        details.refresh()
        search_box.props["placeholder"] = placeholder()
        scroll_to_end(smooth=scroll)
        look_up_later()

    def scroll_to_end(smooth: bool = True) -> None:
        if len(cols.columns) > 1:
            behavior = "smooth" if smooth else "instant"
            client.run_javascript(
                f"const e = getHtmlElement({scroller.id});"
                f" if (e) requestAnimationFrame(() => e.scrollTo({{left: e.scrollWidth, behavior: '{behavior}'}}));"
            )

    # -- layout -----------------------------------------------------------------------

    ui.add_css(CSS)

    with ui.column().classes("eb-page w-full flex-1 min-h-0 gap-2 no-wrap"):
        # The toolbar: the current path, the search (centered: both sides share the room
        # left equally), the tools.
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            with ui.row().classes("items-center gap-1 flex-1 basis-0 min-w-0 no-wrap overflow-hidden").mark("eb-path"):
                crumbs()
            search_box = (
                ui.input(placeholder="Search code or name")
                .props("dense outlined rounded clearable")  # a capsule
                .classes("w-80 shrink")
                .mark("eb-search")
            )
            with search_box.add_slot("prepend"):
                ui.icon("search")
            with search_box.add_slot("append"):
                search_tools()
            with ui.row().classes("items-center justify-end gap-1 flex-1 basis-0 min-w-fit no-wrap"):
                options()
                ui.button(icon="refresh", on_click=refresh).props("flat dense round").tooltip("Refresh").mark(
                    "eb-refresh"
                )
        messages = ui.column().classes("w-full gap-1")
        notices = ui.element("div").classes("hidden")  # never drawn again: the notifications' parent
        # The search results above the columns (they push them down), and the details
        # pane on the right, the full height: the results never cover it.
        with ui.row().classes("w-full flex-1 min-h-0 gap-0 no-wrap"):
            with ui.column().classes("h-full flex-1 min-w-0 gap-0 no-wrap"):
                results_pane()
                scroller = ui.row().classes("w-full flex-1 min-h-0 gap-0 no-wrap overflow-x-auto").mark("eb-columns")
                with scroller:
                    columns()
            details()

    def escape(e: KeyEventArguments) -> None:
        if e.key == "Escape" and e.action.keydown:
            close_results()

    search_box.on("keydown.enter", search)
    search_box.on("keydown.escape", close_results)  # the page's keyboard ignores the inputs
    search_box.on("clear", close_results)
    ui.keyboard(escape, ignore=["input", "textarea"])

    try:
        typed["statuses"] = status_contract.NAMESPACE in await run.io_bound(rt.read_org_modules)
    except Exception:  # noqa: BLE001 - untyped statuses: the next org call says if the org is down
        typed["statuses"] = False
    ok, rows = await fetch(entities.entity_types, {})
    if ok:
        types = {t.name: t for t in rows}
        containers = container_types(rows)
        search_tools.refresh()  # the type filter's menu
    # Open on the client's current context, when there is one the user can still read.
    if not (await open_context()):
        ok, rows = await children(None)
        if ok:
            cols.open_roots(rows)
        render()
    ui.timer(0, scroll_to_end, once=True)
    ui.timer(1.0, follow)
