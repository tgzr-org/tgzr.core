"""The Collections app's pages (V3-D66): home, the collections, the views, a collection at an
entity, a view's table.

Every page reads the org from a thread and follows ``state.changes`` (the org's events, the
context). The app has no collection type's models: forms come from the types' JSON Schemas
(``model_from_schema``), and a collection is read untyped.
"""

from __future__ import annotations

import asyncio
import copy
import urllib.parse
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal

from nicegui import ui
from nicegui.events import SortableEventArguments
from pydantic import BaseModel, ConfigDict, ValidationError
from tgzr.edge.nice_client.actions import ActionMenu
from tgzr.edge.nice_client.entity_path import EntityPath
from tgzr.edge.nice_client.mentions import org_resolve, org_suggest
from tgzr.edge.nice_client.runtime import POLL_INTERVAL, io
from tgzr.edge.nice_client.schema_model import model_from_schema
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.edge.nice_client.settings_editors import EditorInvalid, Hints, make_editor
from tgzr.edge.nice_client.settings_schema import FieldInfo, fields_of
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.entity_collections import EntityCollectionAt, EntityViewAt, MemberAt
from tgzr.libs.nice.controls.color_choice import ColorSelect, color_dot
from tgzr.libs.nice.controls.inline_edit import show_pending
from tgzr.libs.nice.controls.mentions import MentionPicker, Suggestion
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
from tgzr.orgs.modules.status import contract as status_contract

from .app import (
    MODULES,
    MemberDisplay,
    ViewLayout,
    ViewLayouts,
    app,
    collection_menu,
    collection_url,
    collections,
    layouts,
    member_display,
    member_entity,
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


def _entity_picker(
    label: str, *, multiple: bool, clearable: bool = False, value: Sequence[Suggestion] = ()
) -> MentionPicker:
    return MentionPicker(
        org_suggest(_session()),
        trigger="entities",
        kinds={"entity"},
        label=label,
        multiple=multiple,
        clearable=clearable,
        value=value,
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


def _list_url(kind: str, at: str, below: bool = False, collection_type: str = "", holding: str = "") -> str:
    """Quick Access (``kind`` empty), the Collections or the Views page, seen from ``at`` (an
    entity id; empty: the context), with its filters."""
    query = {"at": at, "below": "1" if below else "", "type": collection_type, "holding": holding}
    encoded = urllib.parse.urlencode({k: v for k, v in query.items() if v})
    return app.url(f"/{kind}" + (f"?{encoded}" if encoded else ""))


def _here_entity(at: str) -> EntityRef | None:
    """What a list page is seen from: the entity in its address (``at``), else the context."""
    if not at:
        return app.context.entity
    chain = _session().query(entities.path, {"id": at})
    return EntityRef.from_path(chain) if chain else None


async def _rows_here(
    body: ui.element, here_box: ui.element, empty: str, at: str, go: Callable[[str], None], *args: Any
) -> list[tuple[ListedRow, EntityRef]] | None:
    """The listed rows seen from ``at`` (an entity id; empty: the context; ``_listed``'s other
    arguments follow), each with the entity it is seen from, and "Seen from" its path in
    ``here_box`` (a code or a ``/`` there: ``go(entity id)``, to the page's address for it).
    None: nothing to see from (``empty`` told), it failed (told in ``body``) or the client is
    stopping."""
    try:
        here = await io(_here_entity, at) if at else app.context.entity
    except Exception as e:  # noqa: BLE001 - told in the page (an id that is no entity...)
        _error(body, e)
        return None
    here_box.clear()
    if here is None:
        with here_box:
            ui.label(empty).classes("opacity-70")
        body.clear()
        return None
    try:
        rows = await io(_listed, here.id, *args)
        chain = await io(_session().query, entities.path, {"id": here.id})
    except Exception as e:  # noqa: BLE001 - told in the page
        _error(body, e)
        return None
    if rows is None or not chain:  # the client is stopping
        return None
    with here_box, ui.row().classes("items-center gap-1 opacity-80 no-wrap"):
        ui.label("Seen from")
        EntityPath(_session(), chain, on_pick=lambda e: go(e.id), marker="ec-here")
    above = {r.id for r in chain}
    return [(r, _seen_from(r, here, above)) for r in rows]


_KINDS = {"collections": ("collection", "Collections"), "views": ("view", "Views")}
_ICONS = {"collection": "playlist_add_check", "view": "filter_list"}


@app.page("/", title="Quick Access")
async def home(at: str = "") -> None:
    """The collections and the views ``at`` sees (an entity id; absent: the context), side by
    side: a column's title opens its page (filters, New), a row its collection or view."""
    if not await app.modules_available(MODULES):
        return
    ui.label("Quick Access").classes("text-2xl")
    here_box = ui.row()
    bodies: dict[str, ui.list] = {}
    with ui.grid(columns="repeat(auto-fit, minmax(20rem, 1fr))").classes("w-full gap-6"):
        for page, (kind, title) in _KINDS.items():
            with ui.column().classes("gap-1"):
                ui.button(title, icon="chevron_right", on_click=partial(ui.navigate.to, _list_url(page, at))).props(
                    "flat no-caps icon-right"
                ).classes("text-lg").mark(f"ec-home-{page}")
                bodies[kind] = ui.list().classes("w-full").mark(f"ec-{page}")

    async def show() -> None:
        empty = "Pick a context (an entity) in the header: its collections and views show here."
        go = lambda entity_id: ui.navigate.to(_list_url("", entity_id))  # noqa: E731
        rows = await _rows_here(bodies["collection"], here_box, empty, at, go, False, None, None)
        if rows is None:
            bodies["view"].clear()
            return
        for kind, body in bodies.items():
            _fill(body, kind, rows)

    await show()
    _follow(show)


def _fill(body: ui.element, kind: str, rows: list[tuple[ListedRow, EntityRef]]) -> None:
    body.clear()
    with body:
        shown = [(r, at) for r, at in rows if r.kind == kind]
        if not shown:
            ui.label(f"No {kind} here.").classes("opacity-60").mark(f"ec-no-{kind}")
        for row, at in shown:
            _listed_row(row, at)


@app.page("/collections", title="Collections")
async def collections_page(at: str = "", below: str = "", type: str = "", holding: str = "") -> None:  # noqa: A002
    """The collections ``at`` sees (an entity id; absent: the context); its filters are in the
    URL (``below=1``, ``type``: a collection type, ``holding``: an entity id), so Back returns
    to them."""
    await _list_page("collections", at, below, type, holding)


@app.page("/views", title="Views")
async def views_page(at: str = "", below: str = "", holding: str = "") -> None:
    """The views ``at`` sees (absent: the context); its filters are in the URL (``below=1``,
    ``holding``)."""
    await _list_page("views", at, below, "", holding)


async def _list_page(page: str, at: str, below: str, collection_type: str, holding: str) -> None:
    if not await app.modules_available(MODULES):
        return
    kind, title = _KINDS[page]
    known = await io(collections().types) if kind == "collection" else []
    picked = await org_resolve(_session(), [f"entity:{holding}"]) if holding else []
    if known is None:  # the client is stopping
        return
    with ui.row().classes("items-center gap-3"):
        ui.icon(_ICONS[kind]).classes("text-2xl opacity-80")
        ui.label(title).classes("text-2xl")
        if kind == "collection":
            new = ui.button("New", icon="add", on_click=lambda: new_collection(show, at=seen["id"]))
            new.mark("ec-new-collection")
        else:
            new = ui.button("New", icon="add", on_click=lambda: new_view(show, at=seen["id"])).mark("ec-new-view")
        new.props("dense size=sm")
    here_box = ui.row()
    with ui.row().classes("items-center gap-4 w-full"):
        subtree = ui.switch("Also bound below", value=below == "1").mark("ec-subtree")
        kinds = None
        if kind == "collection":
            type_options = {"": "Every type", **{t.name: t.title for t in known}}
            value = collection_type if collection_type in type_options else ""
            kinds = ui.select(type_options, value=value, label="Collection type").classes("w-56").mark("ec-type")
        containing = _entity_picker("Holding", multiple=False, clearable=True, value=picked).mark("ec-containing")
    body = ui.list().classes("w-full").mark(f"ec-{page}")
    here_url = _list_url(page, at, below == "1", collection_type if kinds is not None else "", holding)
    seen: dict[str, str | None] = {"id": at or None}  # what New binds to (None: the context)

    def go(entity_id: str | None = None) -> None:
        """A filter changed, or "Seen from" walked: to its URL (Back returns here)."""
        held = _picked_ids(containing)
        type_name = (kinds.value or "") if kinds is not None else ""
        url = _list_url(page, entity_id or at, bool(subtree.value), type_name, held[0] if held else "")
        if url != here_url:
            ui.navigate.to(url)

    async def show() -> None:
        empty = f"Pick a context (an entity) in the header: its {page} show here."
        held = _picked_ids(containing)
        type_name = (kinds.value or None) if kinds is not None else None
        rows = await _rows_here(
            body, here_box, empty, at, go, bool(subtree.value), type_name, held[0] if held else None
        )
        if rows is not None:
            _fill(body, kind, rows)

    for changing in (subtree, kinds, containing):
        if changing is not None:
            changing.on_value_change(lambda: go())
    await show()
    _follow(show)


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


class _BoundTo:
    """A New dialog's title with the entity it binds to as a path: a code goes up, a ``/``
    lists children; the dialog then binds to the one picked (``on_change``)."""

    def __init__(
        self, title: str, chain: list[EntityRow], on_change: Callable[[EntityRef], Awaitable[None]] | None = None
    ) -> None:
        self.entity = EntityRef.from_path(chain)
        self._on_change = on_change
        with ui.row().classes("items-center gap-1 no-wrap"):
            ui.label(title).classes("text-lg")
            self._holder = ui.row().classes("items-center text-lg")
        self._draw(chain)

    def _draw(self, chain: list[EntityRow]) -> None:
        self._holder.clear()
        with self._holder:
            EntityPath(_session(), chain, on_pick=self._pick, marker="ec-bound-to")

    async def _pick(self, entity: EntityRef) -> None:
        chain = await io(_session().query, entities.path, {"id": entity.id})
        if not chain:  # the client is stopping
            return
        self.entity = EntityRef.from_path(chain)
        self._draw(chain)
        if self._on_change is not None:
            await self._on_change(self.entity)


async def new_collection(
    reload: Reload | None = None, members: list[str] | None = None, at: str | None = None
) -> str | None:
    """The New collection dialog, bound to ``at`` (an entity id; None: the current context);
    the new collection's id."""
    here = await io(_here_entity, at) if at else app.context.entity
    if here is None:
        ui.notify("Pick a context first: a collection is bound to an entity", type="warning")
        return None
    types: list[TypeRow] = await io(collections().types)
    chain = await io(_session().query, entities.path, {"id": here.id})
    if types is None or not chain:  # the client is stopping
        return None
    by_name = {t.name: t for t in types}
    with ui.dialog() as dialog, ui.card().classes("w-[44rem] max-w-full").mark("ec-new-collection-dialog"):
        bound = _BoundTo("New collection on", chain)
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
                "root_id": bound.entity.id,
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
    types: list[str], status: str, text: str, depth: float | None, order: str, sources: list[Any]
) -> EntityViewCriteria:
    return EntityViewCriteria(
        types=types,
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


async def new_view(reload: Reload | None = None, at: str | None = None) -> str | None:
    """The New view dialog: criteria with a preview from ``at`` (an entity id; None: the
    current context)."""
    here = await io(_here_entity, at) if at else app.context.entity
    if here is None:
        ui.notify("Pick a context first: a view is bound to an entity", type="warning")
        return None
    visible = await io(_listed, here.id, False, None, None)
    chain = await io(_session().query, entities.path, {"id": here.id})
    known_types = await io(_session().query, entities.entity_types)
    if visible is None or not chain or known_types is None:  # the client is stopping
        return None
    sources = await io(_sources, here.id)
    if sources is None:  # the client is stopping
        return None
    entity_types = {t.name: t.title for t in known_types}

    async def rebound(entity: EntityRef) -> None:
        """Bound elsewhere: the collections it sees, and no preview until asked again."""
        sources.clear()
        sources.update(await io(_sources, entity.id) or {})
        source.set_options({"": "No collection", **{i: s.name for i, s in sources.items()}}, value="")
        found.clear()

    with ui.dialog() as dialog, ui.card().classes("w-[52rem] max-w-full").mark("ec-new-view-dialog"):
        bound = _BoundTo("New view on", chain, rebound)
        name = ui.input("Name").classes("w-full").mark("ec-view-name")
        description = ui.input("Description").classes("w-full")
        with ui.row().classes("w-full gap-2"):
            types = ui.select(entity_types, label="Entity types", multiple=True, with_input=True, clearable=True)
            types.classes("grow").props("use-chips").mark("ec-view-types")  # typed text filters the org's types
            status = ui.input("Status").classes("w-40").mark("ec-view-status")
            text = ui.input("Text").classes("w-40").mark("ec-view-text")
            depth = ui.number("Levels below", min=1, max=50).classes("w-32").mark("ec-view-depth")
        order = ui.input("Order by", placeholder="path, -code, attributes.frames, collection").classes("w-full")
        order.mark("ec-view-order")
        with ui.row().classes("w-full gap-2 items-center"):
            choices = {"": "No collection", **{i: s.name for i, s in sources.items()}}
            source = ui.select(choices, value="", label="In collection").classes("grow").mark("ec-view-source")
            member_field = ui.select([], label="Member field", clearable=True).classes("w-40")
            member_field.mark("ec-view-member-field")
            member_value = ui.input("equals").classes("w-40").mark("ec-view-member-value")
        found = ui.column().classes("w-full max-h-64 overflow-auto gap-0").mark("ec-view-preview")

        def pick_source() -> None:
            member_field.set_options(sources[source.value].fields if source.value in sources else [], value=None)

        source.on_value_change(pick_source)
        result: dict[str, Any] = {}

        def criteria() -> EntityViewCriteria | None:
            in_collections: list[Any] = []
            if source.value:
                filters = []
                if member_field.value:
                    filters.append(AttributeFilter(path=member_field.value, op="eq", value=member_value.value))
                in_collections.append({"collection_id": source.value, "member_attributes": filters})
            try:
                return _criteria(
                    list(types.value or []),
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
            preview_button.props("loading")
            try:
                rows = await io(preview, bound.entity.id, c)
            except Exception as e:  # noqa: BLE001 - told in the dialog
                _error(found, e)
                return
            finally:
                preview_button.props(remove="loading")
            with found:
                ui.label(f"{len(rows)} entities below {bound.entity.label}").classes("text-sm opacity-70")
                for r in rows:
                    ui.label(f"{r.code} · {r.type}").classes("text-sm").mark(f"ec-preview-{r.code}")

        async def create() -> None:
            c = criteria()
            if c is None:
                return
            payload = {
                "root_id": bound.entity.id,
                "name": (name.value or "").strip(),
                "description": (description.value or "").strip(),
                "criteria": c.model_dump(mode="json", exclude_defaults=True),
                "columns": [
                    EntityColumn(field="path").model_dump(mode="json"),
                    EntityColumn(field="status").model_dump(mode="json"),
                ],
            }
            create_button.props("loading")
            done = await send("Not created", lambda: _session().command(contract.create_view, payload))
            create_button.props(remove="loading")
            if done is not None:
                result["id"] = done.aggregate_id
                dialog.submit(True)

        with ui.row():
            preview_button = ui.button("Preview", icon="visibility", on_click=show_preview).props("outline")
            preview_button.mark("ec-view-preview-button")
            create_button = ui.button("Create", icon="check", on_click=create).mark("ec-view-create")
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


class _Loaded(BaseModel):
    """A collection page's data, read before the page is drawn."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    contents: Any
    chain: list[EntityRow]
    type_row: TypeRow | None
    levels: list[Any]
    labels: dict[str, str]  # member id -> its path, code or name (as the user chose)
    icons: dict[str, str]  # entity type -> its icon


def _member_paths(members: list[EntityRow]) -> dict[str, str]:
    """Each member's readable path (``PX/EP01/SH010``), one ``entities.path`` per parent."""
    parents: dict[str, str] = {}
    out = {}
    for m in members:
        ids = [i for i in m.path.strip("/").split("/") if i]
        parent = ids[-2] if len(ids) > 1 else ""
        if parent and parent not in parents:
            parents[parent] = "/".join(r.code for r in _session().query(entities.path, {"id": parent}))
        out[m.id] = f"{parents[parent]}/{m.code}" if parent else m.code
    return out


def _load_collection(collection_id: str, at: str, label: str) -> _Loaded:
    """The collection seen from ``at``, the path of ``at`` (root first), its type, its levels,
    its members' labels (``label``: path, code or name) and the entity types' icons."""
    contents = collections().get_untyped(collection_id, at=at)
    types = {t.name: t for t in collections().types()}
    members = [m.entity for m in contents.explain.members]
    if label == "path":
        labels = _member_paths(members)
    else:
        labels = {m.id: (m.name or m.code) if label == "name" else m.code for m in members}
    return _Loaded(
        contents=contents,
        chain=_session().query(entities.path, {"id": at}),
        type_row=types.get(contents.explain.type),
        levels=collections().levels(EntityCollectionRef(collection_id, None), at=at),
        labels=labels,
        icons={t.name: t.icon for t in _session().query(entities.entity_types)},
    )


def _description(text: str) -> None:
    if text:
        ui.label(text).classes("opacity-70 whitespace-pre-line").mark("ec-description")


_OPS = {"eq": "=", "ne": "≠", "in": "in", "lt": "<", "le": "≤", "gt": ">", "ge": "≥", "contains": "contains"}


def _conditions(filters: list[AttributeFilter]) -> str:
    """``frames > 50, status in [ok, retake]``, ``notes is set``."""
    out = []
    for f in filters:
        if f.op == "exists":
            out.append(f"{f.path} is set")
            continue
        value = f"[{', '.join(map(str, f.value))}]" if isinstance(f.value, list) else str(f.value)
        out.append(f"{f.path} {_OPS[f.op]} {value}")
    return ", ".join(out)


def _criteria_summary(criteria: EntityViewCriteria, names: dict[str, str]) -> None:
    """The view's properties under its header: what it lists and in which order."""
    shown: list[tuple[str, str]] = []
    types = [criteria.type] if criteria.type else list(criteria.types)
    shown.append(("Types", ", ".join(types) if types else "any"))
    if criteria.text:
        shown.append(("Text", f"“{criteria.text}” in code or name"))
    if criteria.status:
        shown.append(("Status", criteria.status))
    if criteria.depth:
        shown.append(("Depth", f"{criteria.depth} level{'s' if criteria.depth > 1 else ''} below"))
    if criteria.attributes:
        shown.append(("Attributes", _conditions(criteria.attributes)))
    for source in criteria.in_collections:
        text = names.get(source.collection_id, source.collection_id)
        if source.member_attributes:
            text += f" where {_conditions(source.member_attributes)}"
        if source.attributes:
            text += f" (when the collection's {_conditions(source.attributes)})"
        shown.append(("In collection", text))
    shown.append(("Order", ", ".join(criteria.order_by) if criteria.order_by else "path, code"))
    with ui.row().classes("items-center gap-x-4 gap-y-0 text-sm opacity-70 mt-1").mark("ec-view-criteria"):
        for key, value in shown:
            with ui.row().classes("gap-1 no-wrap").mark(f"ec-view-prop-{key}"):
                ui.label(f"{key}:").classes("font-medium")
                ui.label(value)


def _placement(p: dict[str, Any]) -> tuple[str, str]:
    """A member placement's entity and where it goes (``after <id>``...), from a change's data."""
    anchor = p.get("anchor")
    if isinstance(anchor, dict):
        side = "after" if "after" in anchor else "before"
        return p["entity_id"], f"{side}:{anchor.get(side, '')}"
    return p["entity_id"], str(anchor or "")


def _change_entities(change: Any) -> set[str]:
    """The entity ids a level change names (to show their paths)."""
    found: set[str] = set()
    for m in change.data.get("members", []):
        if isinstance(m, str):
            found.add(m)
        else:
            entity, where = _placement(m) if "anchor" in m else (m["entity_id"], "")
            found.add(entity)
            if ":" in where:
                found.add(where.split(":", 1)[1])
    return found


def _change_lines(change: Any, named: dict[str, str]) -> list[str]:
    """A level change in words (``Add PX / T1``, ``Set PX / T1: status = done``)."""

    def who(entity_id: str) -> str:
        return named.get(entity_id, entity_id)

    def placed(m: dict[str, Any], verb: str) -> str:
        entity, where = _placement(m)
        if ":" in where:
            side, other = where.split(":", 1)
            return f"{verb} {who(entity)} {side} {who(other)}"
        return f"{verb} {who(entity)}" + (f" to {where}" if verb == "Move" and where else "")

    d, kind = change.data, change.kind
    if kind == "Created":
        return [f"Created with {', '.join(who(m) for m in d.get('members', [])) or 'no members'}"] + [
            f"Set {k} = {v}" for k, v in d.get("attributes", {}).items()
        ]
    if kind == "MembersAdded":
        return [placed(m, "Add") for m in d.get("members", [])]
    if kind == "MembersMoved":
        return [placed(m, "Move") for m in d.get("members", [])]
    if kind == "MembersRemoved":
        return [f"Remove {who(m)}" for m in d.get("members", [])]
    if kind == "AttributesSet":
        return [f"Set {k} = {v}" for k, v in d.get("values", {}).items()]
    if kind == "AttributesUnset":
        return [f"Unset {f}" for f in d.get("fields", [])]
    if kind == "MemberAttributesSet":
        return [f"Set {who(m['entity_id'])}: {k} = {v}" for m in d.get("members", []) for k, v in m["values"].items()]
    if kind == "MemberAttributesUnset":
        return [f"Unset {who(m['entity_id'])}: {f}" for m in d.get("members", []) for f in m["fields"]]
    return [kind]


def _seen_from_path(chain: list[EntityRow], root_id: str, go: Callable[[EntityRef], Any]) -> None:
    """ "seen from" the entity's path: a code goes up, a ``/`` lists children (not above the root)."""
    with ui.row().classes("items-center gap-1 opacity-80 no-wrap").mark("ec-seen-from"):
        ui.label("seen from")
        EntityPath(_session(), chain, on_pick=go, top=root_id, marker="ec-seen-from")


def _change(collection_id: str, at: str, *operations: dict[str, Any]) -> Any:
    ref = EntityCollectionRef(collection_id, None)
    return collections()._send(ref, at, list(operations))


@app.page("/collection/{collection_id}")
async def collection_page(collection_id: str, at: str = "") -> None:
    if not await app.modules_available(MODULES):
        return
    body = ui.column().classes("w-full gap-4").mark("ec-collection")
    host = ui.element()  # the dialogs: outside the body, which is drawn again on each change
    filtered = {"text": ""}  # the members' filter, kept when the page is drawn again

    async def change(what: str, *operations: dict[str, Any]) -> None:
        if await send(what, partial(_change, collection_id, at, *operations)) is not None:
            await show()

    async def relabel(e: Any) -> None:
        """Members named by path, code or name: this user's choice, kept."""
        member_display.save(MemberDisplay(label=e.value))
        await show()

    async def show_level(level: Any) -> None:
        """A level's history: each change with who made it and when; Go to that level."""
        history: list[Any] = []
        if level.level is not None:  # a level the user may read
            ref = EntityCollectionRef(collection_id, None)
            try:
                history = await io(partial(collections().level_history, ref, at=level.level)) or []
            except Exception as e:  # noqa: BLE001 - told, the dialog still opens
                ui.notify(f"No history: {e}", type="warning")
        ids = set().union(*(_change_entities(c) for c in history)) if history else set()
        found = await org_resolve(_session(), [f"entity:{i}" for i in sorted(ids)])
        named = {s.id.removeprefix("entity:"): s.label for s in found}
        with host, ui.dialog() as dialog, ui.card().classes("w-[40rem] max-w-full").mark("ec-level-dialog"):
            ui.label(f"Changes at {level.label}").classes("text-lg")
            with ui.column().classes("gap-2 max-h-96 overflow-auto w-full"):
                if level.level is None:
                    ui.label("You may not read this level.").classes("text-sm opacity-70")
                for change in history:
                    with ui.column().classes("gap-0").mark("ec-level-change"):
                        ui.label(f"{change.at:%Y-%m-%d %H:%M} · {change.by_name or change.by}").classes(
                            "text-xs opacity-70"
                        )
                        for text in _change_lines(change, named):
                            ui.label(text).classes("text-sm")
            with ui.row():
                go = ui.button(f"Go to {level.label}", icon="arrow_forward", on_click=lambda: dialog.submit(True))
                go.mark("ec-level-go")
                if level.level is None:
                    go.disable()
                ui.button("Close", on_click=lambda: dialog.submit(False)).props("flat")
        going = await dialog
        dialog.delete()
        if going and level.level is not None:
            ui.navigate.to(collection_url(collection_id, level.level))

    async def add_members() -> None:
        """The Add dialog: entities picked in order, added last at this level."""
        with host, ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full").mark("ec-add-dialog"):
            ui.label("Add members").classes("text-lg")
            adding = _entity_picker("Members", multiple=True).classes("w-full").mark("ec-add-members")
            with ui.row():
                ui.button("Add", icon="add", on_click=lambda: dialog.submit(_picked_ids(adding))).mark("ec-add-confirm")
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
        ids = await dialog
        dialog.delete()
        if ids:
            await change("Not added", *[{"op": "add", "entity_id": i, "anchor": "last"} for i in ids])

    async def show() -> None:
        try:
            loaded = await io(_load_collection, collection_id, at, _my_member_label())
        except Exception as e:  # noqa: BLE001 - told in the page
            _error(body, e)
            return
        if loaded is None:
            return
        contents, chain, type_row, levels = loaded.contents, loaded.chain, loaded.type_row, loaded.levels
        here = EntityRef.from_path(chain)
        raw = contents.explain
        editable = raw.type_installed
        body.clear()
        with body, ui.column().classes("w-full gap-0"):
            with ui.row().classes("items-center gap-3 w-full"):
                ui.icon("playlist_add_check").classes("text-2xl opacity-80")  # as in the lists
                ui.label(raw.name).classes("text-2xl").mark("ec-collection-name")
                ui.badge(type_row.title if type_row else raw.type).props("outline")
                _seen_from_path(chain, raw.root_id, lambda e: ui.navigate.to(collection_url(collection_id, e.id)))
                ui.space()
                ui.toggle(
                    {"path": "Path", "code": "Code", "name": "Name"}, value=_my_member_label(), on_change=relabel
                ).props("dense no-caps size=sm").tooltip("How members are named").mark("ec-member-label")
                with ui.button(icon="more_vert").props("flat round"):
                    ActionMenu(
                        collection_menu, item=EntityCollectionAt(EntityCollectionRef(raw.id, None, raw.name), here)
                    )
            _description(raw.description)
        with body:
            if not editable:
                ui.label("Its type's module is not installed in the org: read only.").classes("text-warning").mark(
                    "ec-read-only"
                )
            _attributes_card(raw, type_row, at, editable, change)
            _members(raw, type_row, here, change, loaded, add_members if editable else None, filtered)
            if raw.hidden:
                ui.label(f"{raw.hidden} members you may not see").classes("text-sm opacity-60").mark("ec-hidden")
            for item in raw.ignored:
                ui.label(f"{item.label}: {item.what}: {item.reason}").classes("text-sm opacity-60").mark("ec-ignored")
            with ui.expansion("Levels", icon="history").classes("w-full").mark("ec-levels"):
                for i, level in enumerate(levels):
                    n = len(level.operations) + len(level.attributes) + len(level.member_attributes)
                    by = level.changed_by_name or level.changed_by  # not a member (a service): its id
                    with ui.row().classes("items-center gap-1 text-sm"):
                        ui.label(f"{level.label}:")
                        count = ui.label(f"{n} changes").mark(f"ec-level-{i}-changes")
                        if n:
                            count.classes("cursor-pointer underline decoration-dotted")
                            count.on("click", partial(show_level, level))
                        if by:
                            ui.label(f"· {by}")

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


def _my_member_label() -> str:
    try:
        return member_display.load().label
    except DocumentInvalid:  # damaged, or saved by another version of the app: the default
        return MemberDisplay().label


def _members(
    raw: Any,
    type_row: TypeRow | None,
    here: EntityRef,
    change: Any,
    loaded: _Loaded,
    add: Reload | None,
    filtered: dict[str, str],
) -> None:
    """The members (drag to reorder, edit, reset, remove); ``add``: the Add dialog (None: read
    only); ``filtered["text"]``: the filter typed (shown members contain it; no drag meanwhile)."""
    editable = add is not None
    at = here.id
    fields = list(((type_row.member_schema if type_row else {}).get("properties") or {}).keys())
    order = [m.entity.id for m in raw.members]

    async def moved(e: SortableEventArguments) -> None:
        new = order[:]
        eid = new.pop(e.old_index)
        new.insert(e.new_index, eid)
        anchor: Any = "first" if e.new_index == 0 else {"after": new[e.new_index - 1]}
        await change("Not moved", {"op": "move", "entity_id": eid, "anchor": anchor})

    rows: list[tuple[ui.row, str]] = []

    def apply_filter() -> None:
        text = filtered["text"].strip().lower()
        for row, haystack in rows:
            row.set_visibility(text in haystack)
        if text or not editable:  # dragging among hidden rows would misplace the move
            sortable.disable()
        else:
            sortable.enable()
        shown = sum(1 for row, _ in rows if row.visible)
        count.set_text(f"{shown} of {len(rows)} members" if text else f"{len(rows)} members")

    def typed(e: Any) -> None:
        filtered["text"] = e.value or ""
        apply_filter()

    with ui.row().classes("items-center gap-2 w-full no-wrap"):
        count = ui.label(f"{len(raw.members)} members").classes("text-lg whitespace-nowrap").mark("ec-count")
        if add is not None:
            ui.button("Add", icon="add", on_click=add).props("flat dense").mark("ec-add")
        _filter_box(filtered["text"], typed)
    with Sortable(on_change=moved).classes("w-full").mark("ec-members") as sortable:
        for m in raw.members:
            label = loaded.labels.get(m.entity.id, m.entity.code)
            values = " ".join(str(v) for v in m.attributes.values())
            haystack = f"{m.entity.code} {m.entity.name or ''} {label} {values}".lower()
            with (
                ui.row()
                .classes("items-center gap-3 w-full no-wrap cursor-move")
                .mark(f"ec-member-{m.entity.code}") as member_row
            ):
                rows.append((member_row, haystack))
                ui.icon("drag_indicator").classes("opacity-50")
                with ui.row().classes("items-center gap-1 no-wrap min-w-32"):
                    ui.icon(loaded.icons.get(m.entity.type) or "label").classes("opacity-70").tooltip(m.entity.type)
                    ui.label(loaded.labels.get(m.entity.id, m.entity.code)).classes(
                        "font-medium whitespace-nowrap"
                    ).mark(f"ec-member-{m.entity.code}-label")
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
                        also=[(member_entity, entity)],
                    )
    apply_filter()


async def _edit_member(member: Any, type_row: TypeRow, change: Any) -> None:
    changed = await _form_dialog(type_row.member_schema, member.attributes, f"{member.entity.code} in this collection")
    if changed:
        await change("Not set", {"op": "set_member_attributes", "entity_id": member.entity.id, "values": changed})


# -- a view at an entity ------------------------------------------------------------------------------------


def _column_title(column: ViewColumn, names: dict[str, str]) -> str:
    """A column's header; a collection column's is ``<collection name>.<field>`` (``names``:
    collection id -> name; a collection not among them shows its field only)."""
    if column.title:
        return column.title
    if isinstance(column, EntityColumn):
        return column.field
    if isinstance(column, AttributeColumn):
        return column.path
    if isinstance(column, SettingsColumn):
        return f"{column.key}.{column.field}"
    name = names.get(column.collection_id)
    return f"{name}.{column.field}" if name else column.field


def _load_view(
    view_id: str,
    at: str,
    columns: list[ViewColumn] | None,
    group_by: list[ViewColumn] | None,
    schemas: dict[str, dict[str, Any]],
) -> tuple[Any, list[EntityRow], dict[str, str], dict[str, dict[str, Any]], Statuses]:
    """The table, the path of the entity it is seen from (root first), the names of the
    collections visible from its root, their types' member schemas (by collection id;
    ``schemas``: by type name, read once per page) and the rows' statuses."""
    table = views().table(EntityViewRef(view_id), at=at, columns=columns, group_by=group_by)
    chain = _session().query(entities.path, {"id": at})
    visible = [r for r in _listed(table.root_id, False, None, None) if r.kind == "collection"]
    names = {r.id: r.name for r in visible}
    if visible and not schemas:
        schemas.update({t.name: t.member_schema for t in collections().types()})
    members = {r.id: schemas[r.type] for r in visible if r.type in schemas}
    return table, chain, names, members, _statuses(table)


Statuses = dict[str, status_contract.EntityChoices]
"""What each row's status may be, by entity id: only the rows whose type has a scheme."""


def _statuses(table: Any) -> Statuses:
    """The rows' status choices when the view shows or groups by the status and the org types
    statuses (the ``status`` module, V3-D75); empty otherwise."""
    shown = [*table.shown_columns, *table.grouped_by]
    if not any(isinstance(c, EntityColumn) and c.field == "status" for c in shown):
        return {}
    if status_contract.NAMESPACE not in app.context.runtime.read_org_modules():  # cached
        return {}
    session = _session()
    ids = [row.entity.id for row in table.rows]
    found: Statuses = {}
    for start in range(0, len(ids), status_contract.MAX_ENTITIES):
        chunk = ids[start : start + status_contract.MAX_ENTITIES]
        for choices in session.q(status_contract.choices, {"entity_ids": chunk}) or []:
            if choices.scheme is not None:
                found[choices.entity_id] = choices
    return found


def _status_color(statuses: Statuses, entity_id: str, code: str) -> str | None:
    """The color of an entity's status in its scheme; None: no scheme, or not in it."""
    choices = statuses.get(entity_id)
    found = choices.find(code) if choices is not None else None
    return found.color if found is not None else None


# -- this user's layout of a view: columns, group by (a user document; absent: the view's default)


Part = Literal["columns", "group_by"]


def _my_layouts() -> ViewLayouts:
    try:
        return layouts.load()
    except DocumentInvalid:  # damaged, or saved by another version of the app: the views' own
        return ViewLayouts()


def _mine(view_id: str, part: Part) -> list[ViewColumn] | None:
    """This user's columns or grouping of the view, or None: the view's default."""
    raw = getattr(_my_layouts().views.get(view_id, ViewLayout()), part)
    if raw is None:
        return None
    try:
        if part == "columns":
            return list(contract.SetViewColumns.model_validate({"columns": raw}).columns)
        return list(contract.SetViewGroupBy.model_validate({"group_by": raw}).group_by)
    except ValidationError:  # a column the contract no longer takes: the view's default
        return None


def _show_sources(shown: bool) -> None:
    """Keep whether this user's views say where inherited values come from."""
    layouts.save(_my_layouts().model_copy(update={"show_sources": shown}))
    state.changes += 1


def _set_mine(view_id: str, part: Part, columns: list[ViewColumn] | None) -> None:
    """Keep this user's columns or grouping of the view; None: back to the view's default."""
    chosen = dict(_my_layouts().views)
    raw = None if columns is None else [c.model_dump(mode="json") for c in columns]
    layout = chosen.get(view_id, ViewLayout()).model_copy(update={part: raw})
    if layout.columns is None and layout.group_by is None:
        chosen.pop(view_id, None)
    else:
        chosen[view_id] = layout
    layouts.save(_my_layouts().model_copy(update={"views": chosen}))
    state.changes += 1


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


def _read_back(write: Callable[[], Any], column: ViewColumn, row: Any) -> Any:
    """``write`` (blocking), then wait until the org's projections holding the cell show it:
    the view read next never shows the old value (read your writes)."""
    done = write()
    position = getattr(done, "position", None)
    if position:
        session = _session()
        if isinstance(column, SettingsColumn):
            session.query(settings.settings_keys, {}, min_position=int(position))
        elif isinstance(column, CollectionColumn):
            session.query(
                contract.list_, {"entity_id": row.entity.id, "scope": "inherited"}, min_position=int(position)
            )
        else:  # the entity's own fields and attributes
            session.query(entities.get_entity, {"id": row.entity.id}, min_position=int(position))
    return done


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


_LOADING_AFTER = 0.5  # seconds: a view slower than this shows the spinner and Cancel


@app.page("/view/{view_id}")
async def view_page(view_id: str, at: str = "") -> None:
    if not await app.modules_available(MODULES):
        return
    waiting: dict[str, Any] = {"task": None, "cancelled": False, "again": False}

    def cancel() -> None:
        """Stop waiting for the view (the org still finishes computing it)."""
        if waiting["task"] is not None:
            waiting["cancelled"] = True
            waiting["task"].cancel()

    with ui.row().classes("items-center gap-2").mark("ec-view-loading") as loading:
        ui.spinner(size="1.5em")
        ui.label("Loading the view...")
        ui.button("Cancel", on_click=cancel).props("flat").mark("ec-view-cancel")
    loading.set_visibility(False)
    body = ui.column().classes("w-full gap-4").mark("ec-view")
    collapsed: set[tuple[str, ...]] = set()  # the groups folded, kept while the grouping is the same
    filtered = {"text": ""}  # the rows' filter, kept when the page is drawn again
    grouped: dict[str, Any] = {"by": None}
    schemas: dict[str, dict[str, Any]] = {}  # the collection types' member schemas, read once
    drawn = {"once": False}  # a table drawn: a cancelled reload keeps it

    async def show() -> None:
        if waiting["task"] is not None:  # already loading: load again once it is done (it may be stale)
            waiting["again"] = True
            return
        mine = {part: _mine(view_id, part) for part in ("columns", "group_by")}
        task = asyncio.ensure_future(io(_load_view, view_id, at, mine["columns"], mine["group_by"], schemas))
        waiting.update(task=task, cancelled=False)
        try:
            done, _ = await asyncio.wait({task}, timeout=_LOADING_AFTER)
            if not done:  # slow: say so, with a way out
                loading.set_visibility(True)
            loaded = await task
        except asyncio.CancelledError:
            if not waiting["cancelled"]:  # the page itself is gone
                raise
            loaded = None
        except Exception as e:  # noqa: BLE001 - told in the page
            _error(body, e)
            return
        finally:
            waiting["task"] = None
            loading.set_visibility(False)
        if waiting["cancelled"]:  # (io gives None for a cancelled call)
            waiting["again"] = False
            if not drawn["once"]:  # a reload cancelled keeps the table shown
                body.clear()
                with body, ui.row().classes("items-center gap-2"):
                    ui.label("Not loaded.").classes("opacity-70").mark("ec-view-cancelled")
                    ui.button("Load", icon="refresh", on_click=show).props("flat").mark("ec-view-load")
            return
        if waiting["again"]:  # asked for while it loaded: what it read may be old
            waiting["again"] = False
            await show()
            return
        if loaded is None:
            return
        drawn["once"] = True
        table, chain, names, member_schemas, statuses = loaded
        here = EntityRef.from_path(chain)
        if table.grouped_by != grouped["by"]:
            grouped["by"] = table.grouped_by
            collapsed.clear()
        body.clear()
        with body, ui.column().classes("w-full gap-0"):
            with ui.row().classes("items-center gap-3 w-full"):
                ui.icon("filter_list").classes("text-2xl opacity-80")  # as in the lists
                ui.label(table.name).classes("text-2xl").mark("ec-view-name")
                _seen_from_path(chain, table.root_id, lambda e: ui.navigate.to(view_url(view_id, e.id)))
                ui.space()
                shown = _my_layouts().show_sources
                ui.switch("Sources", value=shown, on_change=lambda e: _show_sources(e.value)).mark(
                    "ec-show-sources"
                ).tooltip("Show where inherited values come from")
                for part, label, icon, prefix in (
                    ("group_by", "Group by", "segment", "ec-group"),
                    ("columns", "Columns", "view_column", "ec-column"),
                ):
                    edit = partial(_edit_layout, table, part, mine[part] is not None, show)
                    with ui.button(label, icon=icon, on_click=edit).props("flat").mark(f"{prefix}-button"):
                        if mine[part] is not None:
                            ui.badge("*").props("floating rounded").mark(f"{prefix}-yours")
                            ui.tooltip("Only for you: Save as view default or Revert to default in its dialog")
                with ui.button(icon="more_vert").props("flat round"):
                    ActionMenu(view_menu, item=EntityViewAt(EntityViewRef(table.id, table.name), here))
            _description(table.description)
            _criteria_summary(table.criteria, names)
        with body:
            for problem in table.problems:
                ui.label(problem).classes("text-warning").mark("ec-problem")
            with ui.row().classes("items-center gap-2 w-full no-wrap"):
                count = ui.label("").classes("text-lg whitespace-nowrap").mark("ec-count")
                _filter_box(filtered["text"], lambda e: typed(e.value))
            holder = ui.column().classes("w-full")

            def typed(value: str | None) -> None:
                filtered["text"] = value or ""
                draw()

            def draw() -> None:
                text = filtered["text"].strip().lower()
                rows = [r for r in table.rows if text in _row_text(r)]
                count.set_text(f"{len(rows)} of {len(table.rows)} entities" if text else f"{len(table.rows)} entities")
                holder.clear()
                with holder:
                    _table(table, rows, names, member_schemas, statuses, here, at, show, collapsed, fold, shown)

            def fold(key: tuple[str, ...]) -> None:
                collapsed.symmetric_difference_update({key})
                draw()

            draw()
            if table.hidden:
                ui.label(f"{table.hidden} entities you may not see").classes("text-sm opacity-60")

    await show()
    _follow(show)


def _cell_text(cell: Any) -> str:
    return "" if not cell.present or cell.value is None else str(cell.value)


def _filter_box(value: str, on_change: Callable[[Any], None]) -> ui.input:
    """The filter: a capsule with a search icon, as the Entity Browser's search."""
    box = (
        ui.input(placeholder="Filter", value=value, on_change=on_change)
        .props("dense outlined rounded clearable")
        .classes("grow")  # as wide as the row leaves it
        .mark("ec-filter")
    )
    with box.add_slot("prepend"):
        ui.icon("search")
    return box


def _row_text(row: Any) -> str:
    """What a view row's filter looks in: its code, name and cells, lower case."""
    return " ".join([row.entity.code, row.entity.name or "", *(_cell_text(c) for c in row.cells)]).lower()


def _table(
    table: Any,
    rows: list[Any],
    names: dict[str, str],
    member_schemas: dict[str, dict[str, Any]],
    statuses: Statuses,
    here: EntityRef,
    at: str,
    reload: Reload,
    collapsed: set[tuple[str, ...]],
    fold: Callable[[tuple[str, ...]], None],
    show_sources: bool,
) -> None:
    """``rows`` (the table's, filtered) under their group headers (outermost first, each with
    its count, clicked to fold or unfold: ``collapsed`` are the folded ones' keys), then cells."""

    def folded(key: tuple[str, ...], levels: int) -> bool:
        return any(key[: m + 1] in collapsed for m in range(levels))

    keys = [tuple(_cell_text(c) for c in row.groups) for row in rows]
    counts = Counter(key[: n + 1] for key in keys for n in range(len(table.grouped_by)))
    previous: tuple[str, ...] | None = None
    # each column as wide as its content (a path never wraps), the row menu as small as it can be
    template = f"repeat({len(table.shown_columns)}, auto) min-content"
    with ui.grid(columns=template).classes("w-full gap-x-4 gap-y-1 items-center"):
        for column in table.shown_columns:
            ui.label(_column_title(column, names)).classes("font-medium")
        ui.label("")
        for row, key in zip(rows, keys, strict=True):
            for n, column in enumerate(table.grouped_by):
                if previous is not None and key[: n + 1] == previous[: n + 1] or folded(key, n):
                    continue
                value = key[n] or "(none)"
                group = key[: n + 1]
                header = ui.row().classes("items-center gap-1 font-medium mt-2 cursor-pointer no-wrap")
                header.style(f"grid-column: 1 / -1; padding-left: {n * 1.5}rem").mark(f"ec-group-{n}-{value}")
                header.on("click", partial(fold, group))
                with header:
                    ui.icon("chevron_right" if group in collapsed else "expand_more")
                    if isinstance(column, EntityColumn) and column.field == "status":
                        color_dot(_status_color(statuses, row.entity.id, key[n]))
                    ui.label(f"{_column_title(column, names)}: {value} ({counts[group]})")
            previous = key
            if folded(key, len(table.grouped_by)):
                continue
            for i, (column, cell) in enumerate(zip(table.shown_columns, row.cells, strict=True)):
                _cell(table, names, member_schemas, statuses, column, row, cell, i, at, reload, show_sources)
            with ui.button(icon="more_vert").props("flat dense round").classes("justify-self-center"):
                entity = EntityRef.from_row(row.entity)
                ActionMenu(
                    member_menu,
                    item=MemberAt(entity, here, view=EntityViewRef(table.id, table.name)),
                    also=[(member_entity, entity)],
                )


def _field_model(member_schema: dict[str, Any], field: str) -> type[BaseModel] | None:
    """A model of one member field (its type's schema: a choice becomes a dropdown), or None."""
    prop = (member_schema.get("properties") or {}).get(field)
    if prop is None:
        return None
    schema = {"type": "object", "properties": {field: prop}}
    if "$defs" in member_schema:
        schema["$defs"] = member_schema["$defs"]
    return model_from_schema(schema, "Field")


_CASCADING = ("requirements", "env", "map")  # edited level by level, in the Settings app


def _settings_field(column: SettingsColumn, entity_id: str) -> tuple[FieldInfo | None, Hints]:
    """A settings column's field as the Settings app reads it (its key's schema), with the rows
    its hints need (blocking); None: the key or field is gone (a text input then)."""
    session = _session()
    key = next((k for k in session.query(settings.settings_keys, {}) if k.name == column.key), None)
    info = next((f for f in fields_of(key.schema_) if f.name == column.field), None) if key else None
    if info is None:
        return None, Hints()
    rows: dict[str, list[Any]] = {}
    for query in info.queries():
        try:
            rows[query] = list(session.query(query, {}) or [])
        except (QueryFailed, OrgUnavailable, NotSignedIn):
            pass  # the module is gone: edited as the schema says, without its rows
    values: dict[str, Any] = {}
    if info.kind == "schema_from":  # its schema chosen by another field of the key, at the entity
        values = session.query(settings.effective_settings, {"entity_id": entity_id, "key": column.key}).values
    return info, Hints(rows=rows, value_of=values.get)


def _status_options(statuses: Statuses, entity_id: str, current: str) -> dict[str, tuple[str, str | None]] | None:
    """The statuses an entity may have, {code: (label, color)} with ``""`` for none, when its
    type has a scheme (V3-D75); None: any status, typed."""
    choices = statuses.get(entity_id)
    if choices is None:
        return None
    options: dict[str, tuple[str, str | None]] = {"": ("None", None)}
    options.update({s.code: (s.label, s.color) for s in choices.statuses})
    if current not in options:  # kept as it is until changed
        options[current] = (f"{current} (not in the {choices.scheme} scheme)", None)
    return options


def _cell(
    table: Any,
    names: dict[str, str],
    member_schemas: dict[str, dict[str, Any]],
    statuses: Statuses,
    column: ViewColumn,
    row: Any,
    cell: Any,
    index: int,
    at: str,
    reload: Reload,
    show_sources: bool,
) -> None:
    marker = f"ec-cell-{row.entity.code}-{index}"
    text = "" if not cell.present or cell.value is None else str(cell.value)
    status = isinstance(column, EntityColumn) and column.field == "status"
    busy = {"on": False}  # a value written, the view not drawn again yet
    dot: ui.icon | None = None
    with ui.row().classes("items-center gap-1 no-wrap min-h-[1.5rem] rounded") as box:
        if status and row.entity.id in statuses:  # its scheme's color (V3-D75)
            dot = color_dot(_status_color(statuses, row.entity.id, text)).mark(f"{marker}-color")
        label = ui.label(text).mark(marker)
        if isinstance(column, EntityColumn) and column.field == "path":
            label.classes("whitespace-nowrap")
        if show_sources and cell.source is not None and isinstance(column, (SettingsColumn, CollectionColumn)):
            ui.label(origin(cell.source, row.entity.id if isinstance(column, SettingsColumn) else at)).classes(
                "text-xs opacity-60"
            )
        if not (cell.editable or cell.addable):
            return
        if cell.editable:
            label.classes("underline decoration-dotted")
        box.classes("cursor-pointer hover:bg-gray-500/10").mark(f"{marker}-edit")  # empty too: the whole cell

        async def add() -> None:
            """Not a member of the column's collection: add it (at the entity the view is seen
            from) once confirmed; its cells then show the type's defaults, edited as any."""
            assert isinstance(column, CollectionColumn)
            chain = await io(_session().query, entities.path, {"id": row.entity.id})
            if chain is None:  # the client is stopping
                return
            path = "/".join(r.code for r in chain)
            name = names.get(column.collection_id, column.collection_id)
            with ui.dialog() as dialog, ui.card().mark("ec-add-member-dialog"):
                ui.label(f"The entity {path} is not in the collection {name}, add it?")
                with ui.row():
                    ui.button("Add", icon="add", on_click=lambda: dialog.submit(True)).mark("ec-add-member-yes")
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
            added = await dialog
            dialog.delete()
            if not added:
                return
            op = {"op": "add", "entity_id": row.entity.id}
            if await send("Not added", partial(_change, column.collection_id, table.entity_id, op)) is not None:
                await reload()

        async def edit() -> None:
            model = None
            if isinstance(column, CollectionColumn):  # as in the collection: the type's field
                model = _field_model(member_schemas.get(column.collection_id, {}), column.field)
            info: FieldInfo | None = None
            hints = Hints()
            if isinstance(column, SettingsColumn):  # as in the Settings app: the key's field
                found = await io(_settings_field, column, row.entity.id)
                if found is None:  # the client is stopping
                    return
                info, hints = found
            options = _status_options(statuses, row.entity.id, text) if status else None
            with ui.dialog() as dialog, ui.card().mark("ec-cell-dialog"):
                ui.label(f"{row.entity.code}: {_column_title(column, names)}")
                if options is not None:  # the entity's scheme (V3-D75)
                    choice = ColorSelect(options, value=text, label="Status").classes("min-w-48").mark("ec-cell-status")

                    def save() -> None:
                        dialog.submit(_Typed(choice.value or ""))

                elif info is not None and info.kind in _CASCADING:
                    ui.label(f"{info.title} is set level by level: edit it in the Settings app.").mark(
                        "ec-cell-cascading"
                    )
                    save = None

                elif info is not None:
                    editor = make_editor(info, cell.value if cell.present else info.default, "ec-cell-editor", hints)

                    def save() -> None:
                        try:
                            dialog.submit(_Typed(editor.value()))
                        except EditorInvalid as e:
                            ui.notify(str(e), type="warning")

                elif model is not None:
                    assert isinstance(column, CollectionColumn)
                    field = column.field
                    try:
                        start = model.model_validate({field: cell.value} if cell.present else {})
                    except ValidationError:
                        start = model()
                    form = PydanticForm(start, show_submit=False).mark("ec-cell-form")

                    def save() -> None:
                        valid = form.validate()
                        if valid is not None:
                            dialog.submit(_Typed(valid.model_dump(mode="json", by_alias=True).get(field)))

                else:
                    entry = ui.input(value=text).mark("ec-cell-input")

                    def save() -> None:
                        dialog.submit(entry.value)

                with ui.row():
                    if save is not None:
                        ui.button("Save", on_click=save).mark("ec-cell-save")
                    if isinstance(column, (SettingsColumn, CollectionColumn)) and cell.source is not None:
                        ui.button("Reset to inherited", on_click=lambda: dialog.submit(_RESET)).props("flat").mark(
                            "ec-cell-reset"
                        )
                    ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            answer = await dialog
            dialog.delete()
            if answer is None or busy["on"]:
                return
            if answer is _RESET:
                write, what, asked = partial(_reset_cell, table, column, row), "Not reset", None
            else:
                value = answer.value if isinstance(answer, _Typed) else _typed(answer, cell.value)  # a form's: typed
                write, what = partial(_write_cell, table, column, row, value), "Not saved"
                asked = "" if value is None else str(value)
            if box.is_deleted:  # the page drew the cell again meanwhile: the view will show it
                if await send(what, partial(_read_back, write, column, row)) is not None:
                    await reload()
                return
            # The value asked for, dimmed, no clicks, until the view shows it (the inherited one
            # once reset: unknown till then, the old one stays).
            busy["on"] = True
            if asked is not None:
                label.set_text(asked)
                if dot is not None:
                    dot.set_text_color(_status_color(statuses, row.entity.id, asked))
            undo = show_pending(box, f"{marker}-pending")
            done = await send(what, partial(_read_back, write, column, row))
            if done is None:  # refused (told): as it was
                busy["on"] = False
                label.set_text(text)
                if dot is not None:
                    dot.set_text_color(_status_color(statuses, row.entity.id, text))
                undo()
                return
            await reload()  # draws the cell again

        async def clicked() -> None:
            if not busy["on"]:  # its write not shown yet
                # in the page's layout: the page may draw the cell again while it is edited
                with ui.context.client.layout:
                    await (edit() if cell.editable else add())

        box.on("click", clicked)


_RESET = object()


@dataclass(frozen=True)
class _Typed:
    """A cell's new value from its type's form (no guessing from text)."""

    value: Any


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


_ENTITY_FIELDS = ["code", "name", "type", "status", "path"]


class _Source(BaseModel):
    """A collection a column can show: visible from the view's root, with its member fields."""

    name: str
    fields: list[str]


def _sources(root_id: str) -> dict[str, _Source]:
    """The collections visible from ``root_id`` (blocking): id -> name and member fields."""
    schemas = {t.name: t.member_schema for t in collections().types()}
    return {
        r.id: _Source(name=r.name, fields=list((schemas.get(r.type or "", {}).get("properties") or {}).keys()))
        for r in _listed(root_id, False, None, None)
        if r.kind == "collection"
    }


def _setting_keys() -> dict[str, list[str]]:
    """The settings keys of the org (blocking): name -> the fields of its schema."""
    rows = _session().query(settings.settings_keys, {})
    return {r.name: list((r.schema_.get("properties") or {}).keys()) for r in sorted(rows, key=lambda r: r.name)}


def _editor_label(column: ViewColumn, sources: dict[str, _Source]) -> str:
    return f"{column.kind}: {_column_title(column, {i: s.name for i, s in sources.items()})}"


def _column_editor(
    columns: list[ViewColumn],
    sources: dict[str, _Source],
    setting_keys: dict[str, list[str]],
    prefix: str,
    limit: int,
) -> Callable[[], bool]:
    """Edit ``columns`` in place: drag to reorder, remove, add (markers ``<prefix>-...``).
    Each kind shows its own inputs: entity a field; attribute a path; settings a key and a
    field (both dropdowns, from ``setting_keys``); collection one of ``sources`` and one of its
    member fields. Gives whether an input was changed and its column not added."""
    listing = ui.column().classes("w-full gap-1")

    def show_list() -> None:
        listing.clear()
        with listing, Sortable(on_change=moved).classes("w-full").mark(f"{prefix}-list"):
            for i, column in enumerate(columns):
                with ui.row().classes("items-center w-full no-wrap cursor-move").mark(f"{prefix}-row-{i}"):
                    ui.icon("drag_indicator").classes("opacity-50")
                    ui.label(_editor_label(column, sources))
                    ui.space()
                    ui.button(icon="close", on_click=partial(remove, i)).props("flat dense round").mark(
                        f"{prefix}-remove-{i}"
                    )
        if not columns:
            with listing:
                ui.label("None").classes("opacity-60").mark(f"{prefix}-none")

    def moved(e: SortableEventArguments) -> None:
        columns.insert(e.new_index, columns.pop(e.old_index))
        show_list()

    def remove(i: int) -> None:
        columns.pop(i)
        show_list()

    show_list()
    with ui.row().classes("items-center gap-2 w-full"):
        kind = (
            ui.select(["entity", "attribute", "settings", "collection"], value="entity", label="Kind")
            .classes("w-32")
            .mark(f"{prefix}-kind")
        )
        entity_field = ui.select(_ENTITY_FIELDS, value="code", label="Field").classes("grow")
        entity_field.mark(f"{prefix}-entity-field")
        path = ui.input("Attribute path").classes("grow").tooltip("A dotted path").mark(f"{prefix}-path")
        key = ui.select(list(setting_keys), label="Settings key").classes("grow").mark(f"{prefix}-key")
        settings_field = ui.select([], label="Field").classes("grow").mark(f"{prefix}-settings-field")
        source = ui.select({i: s.name for i, s in sources.items()}, label="Collection").classes("grow")
        source.mark(f"{prefix}-collection")
        member_field = ui.select([], label="Member field").classes("grow").mark(f"{prefix}-member-field")
        shown = {
            "entity": [entity_field],
            "attribute": [path],
            "settings": [key, settings_field],
            "collection": [source, member_field],
        }

        def show_inputs() -> None:
            for name, inputs in shown.items():
                for element in inputs:
                    element.set_visibility(name == kind.value)

        def pick_key() -> None:
            fields = setting_keys.get(key.value or "", [])
            settings_field.set_options(fields, value=fields[0] if fields else None)

        def pick_source() -> None:
            fields = sources[source.value].fields if source.value in sources else []
            member_field.set_options(fields, value=fields[0] if fields else None)

        inputs = [kind, entity_field, path, key, settings_field, source, member_field]
        added = {"values": [e.value for e in inputs]}  # as they were when the dialog opened or last added

        def edited() -> bool:
            return [e.value for e in inputs] != added["values"]

        kind.on_value_change(show_inputs)
        source.on_value_change(pick_source)
        key.on_value_change(pick_key)
        show_inputs()

        def add() -> None:
            if len(columns) >= limit:
                ui.notify(f"At most {limit}", type="warning")
                return
            data = {
                "entity": {"kind": "entity", "field": entity_field.value},
                "attribute": {"kind": "attribute", "path": (path.value or "").strip()},
                "settings": {
                    "kind": "settings",
                    "key": key.value or "",
                    "field": settings_field.value or "",
                },
                "collection": {"kind": "collection", "collection_id": source.value, "field": member_field.value},
            }[kind.value]
            try:
                columns.append(contract.SetViewColumns.model_validate({"columns": [data]}).columns[0])
            except ValidationError as e:
                ui.notify(e.errors()[0]["msg"], type="warning")
                return
            added["values"] = [e.value for e in inputs]
            show_list()

        ui.button(icon="add", on_click=add).props("flat round").mark(f"{prefix}-add")
    return edited


async def _discard_edited(prefix: str) -> bool:
    """Ask whether to leave with a column edited and not added."""
    with ui.dialog() as dialog, ui.card().mark(f"{prefix}-discard-dialog"):
        ui.label("A column was edited and not added. Discard it?")
        with ui.row():
            ui.button("Discard", on_click=lambda: dialog.submit(True)).mark(f"{prefix}-discard")
            ui.button("Keep editing", on_click=lambda: dialog.submit(False)).props("flat").mark(
                f"{prefix}-keep-editing"
            )
    answer = await dialog
    dialog.delete()
    return bool(answer)


_PARTS: dict[str, tuple[str, str, int, str]] = {
    "columns": ("Columns", "ec-column", contract.MAX_COLUMNS, "Drag to reorder."),
    "group_by": ("Group by", "ec-group", contract.MAX_GROUP_BY, "Outermost first; drag to reorder."),
}


async def _edit_layout(table: Any, part: Part, mine: bool, reload: Reload) -> None:
    """The Columns or Group by dialog: Apply keeps them for this user only, Save as view
    default sets them on the view for everyone (and drops this user's), Revert to default drops
    this user's. In the page's layout: the page may draw its header (this button) again
    while the dialog is read or open."""
    with ui.context.client.layout:
        await _layout_dialog(table, part, mine, reload)


async def _layout_dialog(table: Any, part: Part, mine: bool, reload: Reload) -> None:
    title, prefix, limit, help_text = _PARTS[part]
    columns: list[ViewColumn] = list(table.shown_columns if part == "columns" else table.grouped_by)
    sources = await io(_sources, table.root_id)
    setting_keys = await io(_setting_keys)
    if sources is None or setting_keys is None:  # the client is stopping
        return
    with ui.dialog() as dialog, ui.card().classes("w-[40rem]").mark(f"{prefix}-dialog"):
        ui.label(title).classes("text-lg")
        whose = "Yours, only for you." if mine else "The view's default."
        ui.label(f"{whose} {help_text}").classes("text-sm opacity-70").mark(f"{prefix}-whose")
        edited = _column_editor(columns, sources, setting_keys, prefix, limit)

        async def leave(answer: str | None) -> None:
            if not edited() or await _discard_edited(prefix):
                dialog.submit(answer)

        with ui.row():
            ui.button("Apply", icon="check", on_click=partial(leave, "apply")).mark(f"{prefix}-apply")
            ui.button("Save as view default", icon="save", on_click=partial(leave, "default")).props("outline").mark(
                f"{prefix}-save-default"
            )
            if mine:
                ui.button("Revert to default", icon="undo", on_click=lambda: dialog.submit("revert")).props(
                    "outline"
                ).mark(f"{prefix}-revert")
            ui.button("Cancel", on_click=partial(leave, None)).props("flat")
    answer = await dialog
    dialog.delete()
    if answer == "apply":
        _set_mine(table.id, part, columns)
    elif answer == "revert":
        _set_mine(table.id, part, None)
    elif answer == "default":
        ref = EntityViewRef(table.id)
        save = views().set_columns if part == "columns" else views().set_group_by
        if await send("Not saved", partial(save, ref, columns)) is None:
            return
        _set_mine(table.id, part, None)  # the view's default is now the same
        ui.notify(f"Saved as the view's {title.lower()}", type="positive")
    else:
        return
    await reload()
