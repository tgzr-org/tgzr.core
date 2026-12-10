"""The Entity Collections pages (V3-D66): the list, a collection at an entity, a view's table.

Every page reads the org from a thread and follows ``state.changes`` (the org's events, the
context). The app has no collection type's models: forms come from the types' JSON Schemas
(``model_from_schema``), and a collection is read untyped.
"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from nicegui import ui
from nicegui.events import SortableEventArguments
from pydantic import BaseModel, ValidationError
from tgzr.edge.nice_client.actions import ActionMenu
from tgzr.edge.nice_client.mentions import org_suggest
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.edge.nice_client.schema_model import model_from_schema
from tgzr.libs.entity_collections import EntityCollectionAt, EntityViewAt, MemberAt
from tgzr.libs.nice.controls.mentions import MentionPicker
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm
from tgzr.libs.nice.data.sortable import Sortable
from tgzr.orgs.contract.builtins import entities, settings
from tgzr.orgs.contract.builtins.entities import AttributeFilter, EntityRef, EntityRow, SearchParams
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections.contract import (
    AttributeColumn,
    CollectionColumn,
    EntityCollectionRef,
    EntityColumn,
    EntityViewCriteria,
    EntityViewRef,
    ListedRow,
    SettingsColumn,
    TypeRow,
    ViewColumn,
)

from .app import (
    MODULES,
    app,
    collection_menu,
    collection_url,
    collections,
    entity_ref,
    member_menu,
    origin,
    send,
    state,
    view_menu,
    view_url,
    views,
)

Reload = Callable[[], Awaitable[None]]


def _session() -> Any:
    return app.context.session


def _follow(show: Reload) -> None:
    """Show again when the org's events or the context changed."""
    seen = {"changes": state.changes}

    async def tick() -> None:
        if state.changes != seen["changes"]:
            seen["changes"] = state.changes
            await show()

    ui.timer(POLL_INTERVAL, tick)


def _error(box: ui.element, e: Exception) -> None:
    box.clear()
    with box:
        ui.label(str(e)).classes("text-negative").mark("ec-error")


def _entity_picker(label: str, *, multiple: bool) -> MentionPicker:
    return MentionPicker(
        org_suggest(_session()), trigger="entities", kinds={"entity"}, label=label, multiple=multiple
    ).classes("grow")


def _picked_ids(picker: MentionPicker) -> list[str]:
    return [p.id.removeprefix("entity:") for p in picker.picked]


# -- the list ------------------------------------------------------------------------------------------


def _listed(at: str, subtree: bool, type_name: str | None, containing: str | None) -> list[ListedRow]:
    params: dict[str, Any] = {"entity_id": at, "scope": "subtree" if subtree else "inherited"}
    if containing:
        params["containing"] = containing
    rows = _session().query(contract.list_, params)
    if type_name:
        rows = [r for r in rows if r.kind == "view" or r.type == type_name]
    return rows


def _seen_from(row: ListedRow, here: EntityRef, above: set[str]) -> EntityRef:
    """A row bound to the context or above is seen from the context; one below, from its root."""
    if row.root_id in above:
        return here
    return EntityRef(row.root_id, code=row.root_code, path=row.root_code)


@app.page("/", title="Entity Collections")
async def index() -> None:
    if not await app.modules_available(MODULES):
        return
    ui.label("Entity Collections").classes("text-2xl")
    here_label = ui.label("").classes("opacity-70").mark("ec-here")
    with ui.row().classes("items-center gap-4 w-full"):
        subtree = ui.switch("Also bound below").mark("ec-subtree")
        kinds = ui.select({"": "Every type"}, value="", label="Collection type").classes("w-56").mark("ec-type")
        containing = _entity_picker("Holding", multiple=False).mark("ec-containing")
        ui.button("New collection", icon="playlist_add", on_click=lambda: new_collection(show)).mark(
            "ec-new-collection"
        )
        ui.button("New view", icon="filter_list", on_click=lambda: new_view(show)).props("outline").mark("ec-new-view")
    with ui.tabs().classes("w-full") as tabs:
        tab_c = ui.tab("Collections").mark("ec-tab-collections")
        tab_v = ui.tab("Views").mark("ec-tab-views")
    with ui.tab_panels(tabs, value=tab_c).classes("w-full"):
        with ui.tab_panel(tab_c):
            body_c = ui.list().classes("w-full").mark("ec-collections")
        with ui.tab_panel(tab_v):
            body_v = ui.list().classes("w-full").mark("ec-views")

    async def show() -> None:
        here = app.context.entity
        if here is None:
            here_label.text = "Pick a context (an entity) in the header: its collections and views show here."
            body_c.clear()
            body_v.clear()
            return
        here_label.text = f"Seen from {here.label}"
        picked = _picked_ids(containing)
        try:
            types: list[TypeRow] = await io(collections().types)
            rows = await io(_listed, here.id, bool(subtree.value), kinds.value or None, picked[0] if picked else None)
            above = {i for i in await io(_ancestor_ids, here.id)}
        except Exception as e:  # noqa: BLE001 - told in the page
            _error(body_c, e)
            return
        if rows is None:  # the client is stopping
            return
        kinds.set_options({"": "Every type", **{t.name: t.title for t in types}}, value=kinds.value)
        for body, kind in ((body_c, "collection"), (body_v, "view")):
            body.clear()
            with body:
                shown = [r for r in rows if r.kind == kind]
                if not shown:
                    ui.label(f"No {kind} here.").classes("opacity-60").mark(f"ec-no-{kind}")
                for row in shown:
                    _listed_row(row, _seen_from(row, here, above))

    subtree.on_value_change(show)
    kinds.on_value_change(show)
    containing.on_value_change(show)
    await show()
    _follow(show)


def _ancestor_ids(entity_id: str) -> list[str]:
    return [r.id for r in _session().query(entities.path, {"id": entity_id})]


def _listed_row(row: ListedRow, at: EntityRef) -> None:
    url = collection_url(row.id, at.id) if row.kind == "collection" else view_url(row.id, at.id)
    with ui.item(on_click=lambda: ui.navigate.to(url)).classes("w-full").mark(f"ec-row-{row.name}"):
        with ui.item_section().props("avatar"):
            ui.icon("playlist_add_check" if row.kind == "collection" else "filter_list")
        with ui.item_section():
            ui.item_label(row.name)
            what = row.type_title if row.kind == "collection" else "view"
            caption = f"{what} · bound to {row.root_code}" + ("" if row.type_installed else " · type not installed")
            ui.item_label(caption).props("caption")
        with ui.item_section().props("side"), ui.button(icon="more_vert").props("flat round dense").on("click.stop"):
            if row.kind == "collection":
                ActionMenu(collection_menu, item=EntityCollectionAt(EntityCollectionRef(row.id, None, row.name), at))
            else:
                ActionMenu(view_menu, item=EntityViewAt(EntityViewRef(row.id, row.name), at))


# -- creating --------------------------------------------------------------------------------------------


async def new_collection(reload: Reload | None = None, members: list[str] | None = None) -> str | None:
    """The New collection dialog, bound to the current context; the new collection's id."""
    here = app.context.entity
    if here is None:
        ui.notify("Pick a context first: a collection is bound to an entity", type="warning")
        return None
    types: list[TypeRow] = await io(collections().types)
    by_name = {t.name: t for t in types}
    with ui.dialog() as dialog, ui.card().classes("w-[44rem] max-w-full").mark("ec-new-collection-dialog"):
        ui.label(f"New collection on {here.label}").classes("text-lg")
        kind = ui.select({t.name: t.title for t in types}, label="Type", value=next(iter(by_name), None))
        kind.classes("w-full").mark("ec-new-type")
        name = ui.input("Name").classes("w-full").mark("ec-new-name")
        description = ui.input("Description").classes("w-full").mark("ec-new-description")
        box = ui.column().classes("w-full")
        forms: dict[str, PydanticForm | None] = {}

        def show_form() -> None:
            box.clear()
            t = by_name.get(kind.value or "")
            with box:
                if t is not None and t.attributes_schema.get("properties"):
                    ui.label("Attributes").classes("text-sm opacity-70")
                    model = model_from_schema(t.attributes_schema, "Attributes")
                    forms["attributes"] = PydanticForm(model(), show_submit=False)
                else:
                    forms["attributes"] = None

        kind.on_value_change(show_form)
        show_form()
        picker = None
        if members is None:
            picker = _entity_picker("Members (in order)", multiple=True).classes("w-full").mark("ec-new-members")
        else:
            ui.label(f"{len(members)} members").classes("text-sm").mark("ec-new-member-count")
        result: dict[str, Any] = {}

        async def create() -> None:
            form = forms.get("attributes")
            attributes = form.validate() if form is not None else None
            if form is not None and attributes is None:
                return
            values = attributes.model_dump(mode="json", by_alias=True, exclude_unset=True) if attributes else {}
            chosen = members if members is not None else _picked_ids(picker) if picker else []
            payload = {
                "type": kind.value,
                "root_id": here.id,
                "name": (name.value or "").strip(),
                "description": (description.value or "").strip(),
                "attributes": values,
                "members": chosen,
            }
            done = await send("Not created", lambda: _session().command(contract.create_collection, payload))
            if done is not None:
                result["id"] = done.aggregate_id
                dialog.submit(True)

        with ui.row():
            ui.button("Create", icon="check", on_click=create).mark("ec-new-create")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    await dialog
    dialog.delete()
    if "id" not in result:
        return None
    ui.notify("Collection created", type="positive")
    if reload is not None:
        await reload()
    return result["id"]


def _criteria(
    types: str, status: str, text: str, depth: float | None, order: str, sources: list[Any]
) -> EntityViewCriteria:
    names = [t.strip() for t in types.split(",") if t.strip()]
    return EntityViewCriteria(
        types=names,
        status=status.strip() or None,
        text=text.strip() or None,
        depth=int(depth) if depth else None,
        order_by=[o.strip() for o in order.split(",") if o.strip()] or None,
        in_collections=sources,
    )


def preview(root: str, criteria: EntityViewCriteria, limit: int = 100) -> list[EntityRow]:
    """What a view with these criteria would give at ``root`` (blocking; the org's search, then
    the source collections folded at ``root``)."""
    search = SearchParams(
        **criteria.model_dump(exclude={"in_collections", "order_by"}),
        order_by=[k for k in (criteria.order_by or []) if k.lstrip("-") != "collection"] or None,
        under=root,
        limit=500,
    )
    rows = [r for r in _session().query(entities.search, search) if not r.archived]
    first: dict[str, int] = {}
    for i, source in enumerate(criteria.in_collections):
        seen = collections().get_untyped(source.collection_id, at=root)
        members = [
            m.entity.id
            for m in seen
            if all(f.matches(seen.attributes) for f in source.attributes)
            and all(f.matches(m.attributes) for f in source.member_attributes)
        ]
        if i == 0:
            first = {m: n for n, m in enumerate(members)}
        rows = [r for r in rows if r.id in set(members)]
    if criteria.order_by and criteria.order_by[0].lstrip("-") == "collection":
        rows.sort(key=lambda r: first.get(r.id, len(first)), reverse=criteria.order_by[0].startswith("-"))
    return rows[:limit]


async def new_view(reload: Reload | None = None) -> str | None:
    """The New view dialog: criteria with a preview from the current context."""
    here = app.context.entity
    if here is None:
        ui.notify("Pick a context first: a view is bound to an entity", type="warning")
        return None
    visible = await io(_listed, here.id, False, None, None)
    sources = {r.id: r.name for r in visible if r.kind == "collection"}
    with ui.dialog() as dialog, ui.card().classes("w-[52rem] max-w-full").mark("ec-new-view-dialog"):
        ui.label(f"New view on {here.label}").classes("text-lg")
        name = ui.input("Name").classes("w-full").mark("ec-view-name")
        description = ui.input("Description").classes("w-full")
        with ui.row().classes("w-full gap-2"):
            types = ui.input("Entity types", placeholder="shot, asset").classes("grow").mark("ec-view-types")
            status = ui.input("Status").classes("w-40").mark("ec-view-status")
            text = ui.input("Text").classes("w-40").mark("ec-view-text")
            depth = ui.number("Levels below", min=1, max=50).classes("w-32").mark("ec-view-depth")
        order = ui.input("Order by", placeholder="path, -code, attributes.frames, collection").classes("w-full")
        order.mark("ec-view-order")
        with ui.row().classes("w-full gap-2 items-center"):
            source = ui.select({"": "No collection", **sources}, value="", label="In collection").classes("grow")
            source.mark("ec-view-source")
            member_field = ui.input("Member field", placeholder="status").classes("w-40").mark("ec-view-member-field")
            member_value = ui.input("equals").classes("w-40").mark("ec-view-member-value")
        found = ui.column().classes("w-full max-h-64 overflow-auto gap-0").mark("ec-view-preview")
        result: dict[str, Any] = {}

        def criteria() -> EntityViewCriteria | None:
            in_collections: list[Any] = []
            if source.value:
                filters = []
                if (member_field.value or "").strip():
                    filters.append(AttributeFilter(path=member_field.value.strip(), op="eq", value=member_value.value))
                in_collections.append({"collection_id": source.value, "member_attributes": filters})
            try:
                return _criteria(
                    types.value or "",
                    status.value or "",
                    text.value or "",
                    depth.value,
                    order.value or "",
                    in_collections,
                )
            except ValidationError as e:
                ui.notify(f"Criteria: {e.errors()[0]['msg']}", type="warning")
                return None

        async def show_preview() -> None:
            c = criteria()
            if c is None:
                return
            found.clear()
            try:
                rows = await io(preview, here.id, c)
            except Exception as e:  # noqa: BLE001 - told in the dialog
                _error(found, e)
                return
            with found:
                ui.label(f"{len(rows)} entities below {here.label}").classes("text-sm opacity-70")
                for r in rows:
                    ui.label(f"{r.code} · {r.type}").classes("text-sm").mark(f"ec-preview-{r.code}")

        async def create() -> None:
            c = criteria()
            if c is None:
                return
            payload = {
                "root_id": here.id,
                "name": (name.value or "").strip(),
                "description": (description.value or "").strip(),
                "criteria": c.model_dump(mode="json", exclude_defaults=True),
                "columns": [
                    EntityColumn(field="code").model_dump(mode="json"),
                    EntityColumn(field="status").model_dump(mode="json"),
                ],
            }
            done = await send("Not created", lambda: _session().command(contract.create_view, payload))
            if done is not None:
                result["id"] = done.aggregate_id
                dialog.submit(True)

        with ui.row():
            ui.button("Preview", icon="visibility", on_click=show_preview).props("outline").mark(
                "ec-view-preview-button"
            )
            ui.button("Create", icon="check", on_click=create).mark("ec-view-create")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    await dialog
    dialog.delete()
    if "id" not in result:
        return None
    ui.notify("View created", type="positive")
    if reload is not None:
        await reload()
    return result["id"]


# -- a collection at an entity ----------------------------------------------------------------------------


def _load_collection(collection_id: str, at: str) -> tuple[Any, EntityRef, TypeRow | None, list[Any]]:
    contents = collections().get_untyped(collection_id, at=at)
    here = entity_ref(at)
    types = {t.name: t for t in collections().types()}
    levels = collections().levels(EntityCollectionRef(collection_id, None), at=at)
    return contents, here, types.get(contents.explain.type), levels


def _change(collection_id: str, at: str, *operations: dict[str, Any]) -> Any:
    ref = EntityCollectionRef(collection_id, None)
    return collections()._send(ref, at, list(operations))


@app.page("/collection/{collection_id}")
async def collection_page(collection_id: str, at: str = "") -> None:
    if not await app.modules_available(MODULES):
        return
    body = ui.column().classes("w-full gap-4").mark("ec-collection")

    async def change(what: str, *operations: dict[str, Any]) -> None:
        if await send(what, partial(_change, collection_id, at, *operations)) is not None:
            await show()

    async def show() -> None:
        try:
            loaded = await io(_load_collection, collection_id, at)
        except Exception as e:  # noqa: BLE001 - told in the page
            _error(body, e)
            return
        if loaded is None:
            return
        contents, here, type_row, levels = loaded
        raw = contents.explain
        editable = raw.type_installed
        body.clear()
        with body:
            with ui.row().classes("items-center gap-3 w-full"):
                ui.label(raw.name).classes("text-2xl").mark("ec-collection-name")
                ui.badge(type_row.title if type_row else raw.type).props("outline")
                ui.label(f"seen from {here.label}").classes("opacity-70").mark("ec-seen-from")
                ui.space()
                with ui.button(icon="more_vert").props("flat round"):
                    ActionMenu(
                        collection_menu, item=EntityCollectionAt(EntityCollectionRef(raw.id, None, raw.name), here)
                    )
            if raw.description:
                ui.label(raw.description).classes("opacity-70")
            if not editable:
                ui.label("Its type's module is not installed in the org: read only.").classes("text-warning").mark(
                    "ec-read-only"
                )
            _attributes_card(raw, type_row, at, editable, change)
            _members(raw, type_row, here, editable, change)
            if editable:
                with ui.row().classes("items-center gap-2 w-full"):
                    adding = _entity_picker("Add members", multiple=True).mark("ec-add-members")

                    async def add() -> None:
                        ids = _picked_ids(adding)
                        if ids:
                            await change("Not added", *[{"op": "add", "entity_id": i, "anchor": "last"} for i in ids])

                    ui.button("Add", icon="add", on_click=add).props("flat").mark("ec-add")
            if raw.hidden:
                ui.label(f"{raw.hidden} members you may not see").classes("text-sm opacity-60").mark("ec-hidden")
            for item in raw.ignored:
                ui.label(f"{item.label}: {item.what}: {item.reason}").classes("text-sm opacity-60").mark("ec-ignored")
            with ui.expansion("Levels", icon="history").classes("w-full").mark("ec-levels"):
                for level in levels:
                    n = len(level.operations) + len(level.attributes) + len(level.member_attributes)
                    who = f" · {level.changed_by}" if level.changed_by else ""
                    ui.label(f"{level.label}: {n} changes{who}").classes("text-sm")

    await show()
    _follow(show)


def _attributes_card(raw: Any, type_row: TypeRow | None, at: str, editable: bool, change: Any) -> None:
    schema = type_row.attributes_schema if type_row else {}
    names = list((schema.get("properties") or {}).keys()) or list(raw.attributes)
    if not names:
        return
    with ui.card().classes("w-full").mark("ec-attributes"):
        with ui.row().classes("items-center w-full"):
            ui.label("Attributes").classes("text-lg")
            ui.space()
            if editable and type_row is not None:
                ui.button(
                    "Set here", icon="edit", on_click=partial(_edit_attributes, raw.attributes, type_row, change)
                ).props("flat dense").mark("ec-attributes-edit")
        for field in names:
            source = raw.attribute_sources.get(field)
            with ui.row().classes("items-center gap-2 w-full"):
                ui.label(field).classes("w-40 opacity-70")
                ui.label(str(raw.attributes.get(field, ""))).mark(f"ec-attribute-{field}")
                ui.label(origin(source, at)).classes("text-xs opacity-60").mark(f"ec-attribute-{field}-origin")
                if editable and source is not None and source.level == at:
                    ui.button(
                        "Reset to inherited",
                        icon="undo",
                        on_click=partial(change, "Not reset", {"op": "unset_attributes", "fields": [field]}),
                    ).props("flat dense").mark(f"ec-attribute-{field}-reset")


async def _edit_attributes(values: dict[str, Any], type_row: TypeRow, change: Any) -> None:
    changed = await _form_dialog(type_row.attributes_schema, values, "Collection attributes")
    if changed:
        await change("Not set", {"op": "set_attributes", "values": changed})


async def _form_dialog(schema: dict[str, Any], values: dict[str, Any], title: str) -> dict[str, Any] | None:
    """A form from a JSON Schema; the fields changed, or None."""
    model = model_from_schema(schema, "Values")
    try:
        start: BaseModel = model.model_validate(values)
    except ValidationError:
        start = model()
    with ui.dialog() as dialog, ui.card().classes("w-[36rem]").mark("ec-form-dialog"):
        ui.label(title).classes("text-lg")
        form = PydanticForm(start, show_submit=False)
        out: dict[str, Any] = {}

        def save() -> None:
            value = form.validate()
            if value is None:
                return
            new = value.model_dump(mode="json", by_alias=True)
            out.update({k: v for k, v in new.items() if values.get(k) != v})
            dialog.submit(True)

        with ui.row():
            ui.button("Save", icon="check", on_click=save).mark("ec-form-save")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    await dialog
    dialog.delete()
    return out or None


def _members(raw: Any, type_row: TypeRow | None, here: EntityRef, editable: bool, change: Any) -> None:
    at = here.id
    fields = list(((type_row.member_schema if type_row else {}).get("properties") or {}).keys())
    order = [m.entity.id for m in raw.members]

    async def moved(e: SortableEventArguments) -> None:
        new = order[:]
        eid = new.pop(e.old_index)
        new.insert(e.new_index, eid)
        anchor: Any = "first" if e.new_index == 0 else {"after": new[e.new_index - 1]}
        await change("Not moved", {"op": "move", "entity_id": eid, "anchor": anchor})

    ui.label(f"{len(raw.members)} members").classes("text-lg")
    with Sortable(on_change=moved).classes("w-full").mark("ec-members") as sortable:
        for m in raw.members:
            with ui.row().classes("items-center gap-3 w-full no-wrap cursor-move").mark(f"ec-member-{m.entity.code}"):
                ui.icon("drag_indicator").classes("opacity-50")
                ui.label(m.entity.code).classes("w-32 font-medium")
                ui.label(m.entity.type).classes("w-24 text-sm opacity-70")
                for field in fields:
                    source = m.sources.get(field)
                    with ui.column().classes("gap-0"):
                        ui.label(str(m.attributes.get(field, ""))).mark(f"ec-member-{m.entity.code}-{field}")
                        ui.label(origin(source, at)).classes("text-xs opacity-60")
                ui.space()
                if editable and type_row is not None:
                    ui.button(icon="edit", on_click=partial(_edit_member, m, type_row, change)).props(
                        "flat dense round"
                    ).tooltip("Set here").mark(f"ec-member-{m.entity.code}-edit")
                    set_here = [f for f, s in m.sources.items() if s.level == at]
                    if set_here:
                        ui.button(
                            icon="undo",
                            on_click=partial(
                                change,
                                "Not reset",
                                {"op": "unset_member_attributes", "entity_id": m.entity.id, "fields": set_here},
                            ),
                        ).props("flat dense round").tooltip("Reset to inherited").mark(
                            f"ec-member-{m.entity.code}-reset"
                        )
                    ui.button(
                        icon="remove_circle_outline",
                        on_click=partial(change, "Not removed", {"op": "remove", "entity_id": m.entity.id}),
                    ).props("flat dense round").tooltip("Remove here").mark(f"ec-member-{m.entity.code}-remove")
                with ui.button(icon="more_vert").props("flat dense round"):
                    entity = EntityRef.from_row(m.entity)
                    ActionMenu(
                        member_menu,
                        item=MemberAt(entity, here, collection=EntityCollectionRef(raw.id, None, raw.name)),
                    )
    if not editable:
        sortable.disable()


async def _edit_member(member: Any, type_row: TypeRow, change: Any) -> None:
    changed = await _form_dialog(type_row.member_schema, member.attributes, f"{member.entity.code} in this collection")
    if changed:
        await change("Not set", {"op": "set_member_attributes", "entity_id": member.entity.id, "values": changed})


# -- a view at an entity ------------------------------------------------------------------------------------


def _column_title(column: ViewColumn) -> str:
    if column.title:
        return column.title
    if isinstance(column, EntityColumn):
        return column.field
    if isinstance(column, AttributeColumn):
        return column.path
    if isinstance(column, SettingsColumn):
        return f"{column.key}.{column.field}"
    return column.field


def _load_view(view_id: str, at: str) -> tuple[Any, EntityRef]:
    return views().table(EntityViewRef(view_id), at=at), entity_ref(at)


def _write_cell(table: Any, column: ViewColumn, row: Any, value: Any) -> Any:
    """Write a cell where its data lives (blocking)."""
    session = _session()
    entity = row.entity
    if isinstance(column, EntityColumn):
        if column.field == "status":
            return session.command(entities.change_status, {"status": value}, aggregate_id=entity.id)
        names = {"code": entity.code, "name": entity.name, column.field: value}
        return session.command(entities.rename_entity, names, aggregate_id=entity.id)
    if isinstance(column, AttributeColumn):
        attributes = copy.deepcopy(dict(entity.attributes))
        node = attributes
        *parents, last = column.path.split(".")
        for p in parents:
            node = node.setdefault(p, {})
        node[last] = value
        return session.command(entities.change_attributes, {"attributes": attributes}, aggregate_id=entity.id)
    if isinstance(column, SettingsColumn):
        payload = {"entity_id": entity.id, "key": column.key, "values": {column.field: value}}
        return session.command(settings.set_settings, payload)
    assert isinstance(column, CollectionColumn)
    return _change(
        column.collection_id,
        table.entity_id,
        {"op": "set_member_attributes", "entity_id": entity.id, "values": {column.field: value}},
    )


def _reset_cell(table: Any, column: ViewColumn, row: Any) -> Any:
    if isinstance(column, SettingsColumn):
        payload = {"entity_id": row.entity.id, "key": column.key, "fields": [column.field]}
        return _session().command(settings.unset_settings, payload)
    assert isinstance(column, CollectionColumn)
    return _change(
        column.collection_id,
        table.entity_id,
        {"op": "unset_member_attributes", "entity_id": row.entity.id, "fields": [column.field]},
    )


@app.page("/view/{view_id}")
async def view_page(view_id: str, at: str = "") -> None:
    if not await app.modules_available(MODULES):
        return
    body = ui.column().classes("w-full gap-4").mark("ec-view")

    async def show() -> None:
        try:
            loaded = await io(_load_view, view_id, at)
        except Exception as e:  # noqa: BLE001 - told in the page
            _error(body, e)
            return
        if loaded is None:
            return
        table, here = loaded
        body.clear()
        with body:
            with ui.row().classes("items-center gap-3 w-full"):
                ui.label(table.name).classes("text-2xl").mark("ec-view-name")
                ui.label(f"seen from {here.label}").classes("opacity-70").mark("ec-seen-from")
                ui.space()
                ui.button("Columns", icon="view_column", on_click=partial(_edit_columns, table, show)).props(
                    "flat"
                ).mark("ec-columns")
                with ui.button(icon="more_vert").props("flat round"):
                    ActionMenu(view_menu, item=EntityViewAt(EntityViewRef(table.id, table.name), here))
            for problem in table.problems:
                ui.label(problem).classes("text-warning").mark("ec-problem")
            ui.label(f"{len(table.rows)} entities").classes("opacity-70").mark("ec-count")
            with ui.grid(columns=len(table.columns) + 1).classes("w-full gap-x-4 gap-y-1 items-center"):
                for column in table.columns:
                    ui.label(_column_title(column)).classes("font-medium")
                ui.label("")
                for row in table.rows:
                    for i, (column, cell) in enumerate(zip(table.columns, row.cells, strict=True)):
                        _cell(table, column, row, cell, i, at, show)
                    with ui.button(icon="more_vert").props("flat dense round"):
                        ActionMenu(
                            member_menu,
                            item=MemberAt(
                                EntityRef.from_row(row.entity), here, view=EntityViewRef(table.id, table.name)
                            ),
                        )
            if table.hidden:
                ui.label(f"{table.hidden} entities you may not see").classes("text-sm opacity-60")

    await show()
    _follow(show)


def _cell(table: Any, column: ViewColumn, row: Any, cell: Any, index: int, at: str, reload: Reload) -> None:
    marker = f"ec-cell-{row.entity.code}-{index}"
    text = "" if not cell.present or cell.value is None else str(cell.value)
    with ui.row().classes("items-center gap-1 no-wrap"):
        label = ui.label(text).mark(marker)
        if cell.source is not None and isinstance(column, (SettingsColumn, CollectionColumn)):
            ui.label(origin(cell.source, row.entity.id if isinstance(column, SettingsColumn) else at)).classes(
                "text-xs opacity-60"
            )
        if not cell.editable:
            return
        label.classes("cursor-pointer underline decoration-dotted")

        async def edit() -> None:
            with ui.dialog() as dialog, ui.card().mark("ec-cell-dialog"):
                ui.label(f"{row.entity.code}: {_column_title(column)}")
                entry = ui.input(value=text).mark("ec-cell-input")
                with ui.row():
                    ui.button("Save", on_click=lambda: dialog.submit(entry.value)).mark("ec-cell-save")
                    if isinstance(column, (SettingsColumn, CollectionColumn)) and cell.source is not None:
                        ui.button("Reset to inherited", on_click=lambda: dialog.submit(_RESET)).props("flat").mark(
                            "ec-cell-reset"
                        )
                    ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            answer = await dialog
            dialog.delete()
            if answer is None:
                return
            if answer is _RESET:
                done = await send("Not reset", partial(_reset_cell, table, column, row))
            else:
                done = await send("Not saved", partial(_write_cell, table, column, row, _typed(answer, cell.value)))
            if done is not None:
                await reload()

        label.on("click", edit)


_RESET = object()


def _typed(text: str, current: Any) -> Any:
    """The text typed in a cell, as the type of the value it replaces."""
    if isinstance(current, bool):
        return text.strip().lower() in ("1", "true", "yes", "on")
    for kind in (int, float):
        if isinstance(current, kind):
            try:
                return kind(text)
            except ValueError:
                return text
    return text


class _ColumnForm(BaseModel):
    kind: str = "entity"
    field: str = ""
    key: str = ""
    path: str = ""
    collection_id: str = ""


async def _edit_columns(table: Any, reload: Reload) -> None:
    columns: list[ViewColumn] = list(table.columns)
    with ui.dialog() as dialog, ui.card().classes("w-[40rem]").mark("ec-columns-dialog"):
        ui.label("Columns").classes("text-lg")
        listing = ui.column().classes("w-full gap-1")

        def show_list() -> None:
            listing.clear()
            with listing:
                for i, column in enumerate(columns):
                    with ui.row().classes("items-center w-full"):
                        ui.label(f"{column.kind}: {_column_title(column)}")
                        ui.space()
                        ui.button(icon="close", on_click=partial(remove, i)).props("flat dense round").mark(
                            f"ec-column-remove-{i}"
                        )

        def remove(i: int) -> None:
            columns.pop(i)
            show_list()

        show_list()
        with ui.row().classes("items-center gap-2 w-full"):
            kind = (
                ui.select(["entity", "attribute", "settings", "collection"], value="entity", label="Kind")
                .classes("w-32")
                .mark("ec-column-kind")
            )
            first = ui.input("field, path or key").classes("grow").mark("ec-column-first")
            second = ui.input("field (settings, collection id)").classes("grow").mark("ec-column-second")

            def add() -> None:
                a, b = (first.value or "").strip(), (second.value or "").strip()
                data = {
                    "entity": {"kind": "entity", "field": a},
                    "attribute": {"kind": "attribute", "path": a},
                    "settings": {"kind": "settings", "key": a, "field": b},
                    "collection": {"kind": "collection", "collection_id": b, "field": a},
                }[kind.value]
                try:
                    columns.append(contract.SetViewColumns.model_validate({"columns": [data]}).columns[0])
                except ValidationError as e:
                    ui.notify(e.errors()[0]["msg"], type="warning")
                    return
                show_list()

            ui.button(icon="add", on_click=add).props("flat round").mark("ec-column-add")
        with ui.row():
            ui.button("Save", icon="check", on_click=lambda: dialog.submit(True)).mark("ec-columns-save")
            ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
    saved = await dialog
    dialog.delete()
    if saved and await send("Not saved", partial(views().set_columns, EntityViewRef(table.id), columns)) is not None:
        await reload()
