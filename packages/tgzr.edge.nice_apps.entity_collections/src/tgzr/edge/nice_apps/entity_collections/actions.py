"""The Collections app's actions (V3-D58, V3-D66).

- In the entity contexts (the entity browser's menu and details, Manage's Context page):
  **Add to collection...** (at the collection's root), **Remove from collection...** (at the
  level that added it), **Collections containing this**, **Views showing this**.
- On a view (``entity_collections.view_menu``): **Make collection...** (its entities, in order,
  bound to the entity it is seen from) and **Add to collection...**.
- On a collection or a view: **Rename...** and **Delete**.
"""

from __future__ import annotations

from functools import partial
from typing import Any, Literal

from nicegui import ui
from pydantic import BaseModel, Field, create_model
from tgzr.edge.nice_client.actions import ActionCtx, ActionResult
from tgzr.edge.nice_client.runtime import io
from tgzr.libs.entity_collections import EntityCollectionAt, EntityCollectionError, EntityViewAt
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.modules.entity_collections import contract
from tgzr.orgs.modules.entity_collections.contract import EntityCollectionRef, ListedRow

from .app import MODULES, app, collection_url, collections, view_url, views

ENTITY_CONTEXTS = ["entity_browser.entity_menu", "entity_browser.detail_pane", "manage.context"]


def _listed(at: str, *, kind: str | None = None, containing: str | None = None) -> list[ListedRow]:
    params: dict[str, Any] = {"entity_id": at}
    if kind:
        params["kind"] = kind
    if containing:
        params["containing"] = containing
    return app.context.session.query(contract.list_, params)


def _choice(title: str, rows: list[ListedRow]) -> tuple[type[BaseModel], dict[str, ListedRow]]:
    """A model with one choice among ``rows`` (labels unique: the root's code when names repeat)."""
    by_label: dict[str, ListedRow] = {}
    for r in rows:
        label = r.name if r.name not in by_label else f"{r.name} ({r.root_code})"
        by_label[label] = r
    labels = tuple(by_label)
    model = create_model(title, choice=(Literal[labels], Field(labels[0], title=title)))  # type: ignore[valid-type]
    return model, by_label


async def _pick(ctx: ActionCtx, rows: list[ListedRow], title: str, submit: str) -> ListedRow | None:
    model, by_label = _choice("Collection", rows)
    answer = await ctx.ask(model, title=title, submit_label=submit)
    return by_label[answer.choice] if answer is not None else None  # type: ignore[attr-defined]


# -- in the entity contexts ---------------------------------------------------------------------------------


@app.action(
    "add_to_collection",
    title="Add to collection...",
    icon="playlist_add",
    contexts=ENTITY_CONTEXTS,
    item=EntityRef,
    modules=MODULES,
    group="entity_collections",
    tooltip="Add this entity to a collection bound to it or above (for everyone seeing the collection)",
)
async def add_to_collection(ctx: ActionCtx) -> ActionResult | None:
    rows = await io(partial(_listed, ctx.item.id, kind="collection"))
    if not rows:
        return ActionResult.notify("No collection is bound to this entity or above", type="warning")
    row = await _pick(ctx, rows, f"Add {ctx.item.label} to", "Add")
    if row is None:
        return None
    ref = EntityCollectionRef(row.id, None, row.name)

    def add() -> None:
        with collections().edit(ref, at=row.root_id) as e:
            e.add(ctx.item.id)

    try:
        await io(add)
    except EntityCollectionError as e:
        return ActionResult.notify(str(e), type="warning")
    return ActionResult.notify(f"{ctx.item.label} added to {row.name}")


@app.action(
    "remove_from_collection",
    title="Remove from collection...",
    icon="playlist_remove",
    contexts=ENTITY_CONTEXTS,
    item=EntityRef,
    modules=MODULES,
    group="entity_collections",
    tooltip="Remove this entity from a collection holding it, at the level that added it",
)
async def remove_from_collection(ctx: ActionCtx) -> ActionResult | None:
    rows = await io(partial(_listed, ctx.item.id, kind="collection", containing=ctx.item.id))
    if not rows:
        return ActionResult.notify("No collection holds this entity here", type="warning")
    row = await _pick(ctx, rows, f"Remove {ctx.item.label} from", "Remove")
    if row is None:
        return None

    def remove() -> str:
        contents = collections().get_untyped(row.id, at=ctx.item.id)
        member = contents.get(ctx.item.id)
        level = member.added_by.level if member is not None else None
        if level is None:
            raise EntityCollectionError("it was added at a level you may not read: ask who manages it")
        with collections().edit(EntityCollectionRef(row.id, None), at=level) as e:
            e.remove(ctx.item.id)
        return member.added_by.label if member is not None else ""

    try:
        label = await io(remove)
    except EntityCollectionError as e:
        return ActionResult.notify(str(e), type="warning")
    return ActionResult.notify(f"{ctx.item.label} removed from {row.name} at {label}")


async def _show_rows(title: str, rows: list[ListedRow], at: str, marker: str) -> None:
    client = ui.context.client
    with client, ui.dialog() as dialog, ui.card().classes("min-w-[28rem]").mark(marker):
        ui.label(title).classes("text-lg")
        if not rows:
            ui.label("None.").classes("opacity-60").mark(f"{marker}-none")
        for r in rows:  # bound to ``at`` or above: seen from ``at``
            url = collection_url(r.id, at) if r.kind == "collection" else view_url(r.id, at)
            ui.link(f"{r.name} · bound to {r.root_code}", url).mark(f"{marker}-{r.name}")
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.on("hide", dialog.delete)
    dialog.open()


@app.action(
    "collections_containing",
    title="Collections containing this",
    icon="playlist_add_check",
    contexts=ENTITY_CONTEXTS,
    item=EntityRef,
    modules=MODULES,
    group="entity_collections",
)
async def collections_containing(ctx: ActionCtx) -> None:
    rows = await io(partial(_listed, ctx.item.id, kind="collection", containing=ctx.item.id))
    await _show_rows(f"Collections holding {ctx.item.label}", rows, ctx.item.id, "ec-containing-dialog")


@app.action(
    "views_showing",
    title="Views showing this",
    icon="filter_list",
    contexts=ENTITY_CONTEXTS,
    item=EntityRef,
    modules=MODULES,
    group="entity_collections",
    tooltip="The views giving this entity, each seen from its parent",
)
async def views_showing(ctx: ActionCtx) -> ActionResult | None:
    parent = await io(_parent, ctx.item.id)
    if parent is None:
        return ActionResult.notify("A view gives entities below the entity it is seen from: this one has no parent")
    rows = await io(partial(_listed, parent.id, kind="view", containing=ctx.item.id))
    await _show_rows(f"Views giving {ctx.item.label} (seen from {parent.code})", rows, parent.id, "ec-showing-dialog")
    return None


def _parent(entity_id: str) -> Any:
    rows = app.context.session.query(entities.path, {"id": entity_id})
    return rows[-2] if len(rows) > 1 else None


# -- on a view ------------------------------------------------------------------------------------------------


class _MakeCollection(BaseModel):
    name: str = Field(default="", min_length=1, max_length=200)


@app.action(
    "make_collection",
    title="Make collection...",
    icon="playlist_add",
    contexts=["entity_collections.view_menu"],
    item=EntityViewAt,
    group="entity_collections",
    tooltip="A collection of this view's entities, in order, bound to the entity it is seen from",
)
async def make_collection(ctx: ActionCtx) -> ActionResult | None:
    item: EntityViewAt = ctx.item
    types = await io(collections().types)
    titles = {t.title: t for t in types}
    form = create_model(
        "MakeCollection",
        __base__=_MakeCollection,
        type=(Literal[tuple(titles)], Field(next(iter(titles)), title="Type")),  # type: ignore[valid-type]
    )
    answer = await ctx.ask(form, title=f"Make a collection from {item.view.name or 'this view'}", submit_label="Make")
    if answer is None:
        return None
    t = titles[answer.type]  # type: ignore[attr-defined]

    def make() -> tuple[str, list[str]]:
        found = views().get(item.view, at=item.at.id)
        kept = [e for e in found if not t.accepts or e.type in t.accepts]
        left = [e.code for e in found if e not in kept]
        payload = {
            "type": t.name,
            "root_id": item.at.id,
            "name": answer.name,  # type: ignore[attr-defined]
            "members": [e.id for e in kept],
        }
        result = app.context.session.command(contract.create_collection, payload)
        return result.aggregate_id, left

    try:
        collection_id, left = await io(make)
    except Exception as e:  # noqa: BLE001 - told to the user (a refusal)
        return ActionResult.notify(str(e), type="warning")
    note = f"; left out (not a {', '.join(t.accepts)}): {', '.join(left)}" if left else ""
    return ActionResult.navigate(collection_url(collection_id, item.at.id), notify=f"Collection made{note}")


@app.action(
    "add_view_to_collection",
    title="Add to collection...",
    icon="playlist_add",
    contexts=["entity_collections.view_menu"],
    item=EntityViewAt,
    group="entity_collections",
    tooltip="Add this view's entities (not yet members) to a collection, at the entity it is seen from",
)
async def add_view_to_collection(ctx: ActionCtx) -> ActionResult | None:
    item: EntityViewAt = ctx.item
    rows = await io(partial(_listed, item.at.id, kind="collection"))
    if not rows:
        return ActionResult.notify("No collection is bound to this entity or above", type="warning")
    row = await _pick(ctx, rows, "Add the view's entities to", "Add")
    if row is None:
        return None
    accepts = {t.name: t.accepts for t in await io(collections().types)}.get(row.type or "", [])

    def add() -> tuple[int, list[str]]:
        found = views().get(item.view, at=item.at.id)
        ref = EntityCollectionRef(row.id, None)
        added, left = 0, []
        with collections().edit(ref, at=item.at.id) as e:
            for entity in found:
                if accepts and entity.type not in accepts:
                    left.append(entity.code)
                elif entity.id not in e.members:
                    e.add(entity.id)
                    added += 1
        return added, left

    try:
        added, left = await io(add)
    except EntityCollectionError as e:
        return ActionResult.notify(str(e), type="warning")
    note = f"; left out: {', '.join(left)}" if left else ""
    return ActionResult.notify(f"{added} added to {row.name}{note}")


# -- rename and delete ------------------------------------------------------------------------------------------


class _Rename(BaseModel):
    name: str = Field(default="", min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


def _what(item: Any) -> tuple[str, Any, Any, Any]:
    """(kind, id, rename ref, delete ref)."""
    if isinstance(item, EntityCollectionAt):
        return "collection", item.collection.id, contract.rename_collection, contract.delete_collection
    return "view", item.view.id, contract.rename_view, contract.delete_view


@app.action(
    "rename",
    title="Rename...",
    icon="edit",
    contexts=["entity_collections.collection_menu", "entity_collections.view_menu"],
    group="manage",
    order=-10,
)
async def rename(ctx: ActionCtx) -> ActionResult | None:
    kind, target, ref, _ = _what(ctx.item)
    current = ctx.item.collection.name if kind == "collection" else ctx.item.view.name
    answer = await ctx.ask(
        _Rename,
        title=f"Rename the {kind}",
        values=_Rename.model_construct(name=current, description=""),
        submit_label="Rename",
    )
    if answer is None:
        return None
    try:
        await io(lambda: app.context.session.command(ref, answer.model_dump(), aggregate_id=target))
    except Exception as e:  # noqa: BLE001 - told to the user
        return ActionResult.notify(str(e), type="warning")
    return ActionResult.refresh_page(notify=f"Renamed {answer.name}")


class _Confirm(BaseModel):
    confirm: bool = Field(default=False, title="Delete it for everyone, at every level")


@app.action(
    "delete",
    title="Delete...",
    icon="delete",
    contexts=["entity_collections.collection_menu", "entity_collections.view_menu"],
    group="manage",
    order=-20,
)
async def delete(ctx: ActionCtx) -> ActionResult | None:
    kind, target, _, ref = _what(ctx.item)
    answer = await ctx.ask(_Confirm, title=f"Delete the {kind}?", submit_label="Delete")
    if answer is None or not answer.confirm:
        return None
    try:
        await io(lambda: app.context.session.command(ref, {}, aggregate_id=target))
    except Exception as e:  # noqa: BLE001 - told to the user
        return ActionResult.notify(str(e), type="warning")
    return ActionResult.navigate(app.url(f"/{kind}s"), notify=f"The {kind} is deleted")
