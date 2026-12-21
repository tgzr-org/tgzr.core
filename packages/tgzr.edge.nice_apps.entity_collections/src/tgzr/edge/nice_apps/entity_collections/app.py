"""Collections (V3-D66): the app, its action contexts, its services, what pages follow.

======================================  =========================================================
``/`` (Quick Access)                    the collections and the views the current context
                                        sees, side by side: a column's title opens its page
``/collections``, ``/views``            the collections, the views (also bound below, by type,
                                        holding an entity; filters in the URL); New
``/collection/{id}?at=``                a collection seen from an entity (:mod:`.pages`)
``/view/{id}?at=``                      a view seen from an entity: its table
``EntityCollectionsService``,           the client's, cached per (collection or view, entity)
``EntityViewsService``                  until the org's events change them
``entity_collections.collection_menu``  action contexts (V3-D58): a collection's, a view's and
``entity_collections.view_menu``        a member's menu (items in ``tgzr.libs.entity_collections``)
``entity_collections.member_menu``
``entity_collections.member_entity``    the member's entity (EntityRef), in the member's menu
Actions                                 in the entity contexts and these menus (:mod:`.actions`)
Tiles                                   a collection and a view on the home screen (:mod:`.tiles`)
======================================  =========================================================
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.runtime import io
from tgzr.edge.nice_client.services import ServicePriority
from tgzr.libs.entity_collections import (
    EntityCollectionAt,
    EntityCollectionError,
    EntityCollections,
    EntityCollectionsService,
    EntityViewAt,
    EntityViews,
    EntityViewsService,
    MemberAt,
)
from tgzr.orgs.contract.builtins import entities
from tgzr.orgs.contract.builtins.entities import EntityRef
from tgzr.orgs.modules.entity_collections.contract import CollectionContents, ViewContents

__all__ = [
    "MemberDisplay",
    "ViewLayout",
    "ViewLayouts",
    "app",
    "collection_menu",
    "layouts",
    "member_display",
    "member_entity",
    "member_menu",
    "state",
    "view_menu",
]

MODULES = ["entity_collections"]

app = NiceApp(
    "entity_collections",
    title="Collections",
    description="Ordered lists of entities bound to an entity (reviews, deliveries, playlists) and saved "
    "searches seen from each entity.",
    icon="playlist_add_check",
    client_api=">=3.8,<4",  # 3.2: actions; 3.3: tiles offered for an item; 3.4: EntityPath; 3.8: settings field editors
)

# Where other packages' actions show (V3-D58): part of this app's API; the items come from
# tgzr.libs.entity_collections, so an action package never imports this app.
collection_menu = app.action_context(
    "collection_menu",
    kind="menu",
    item=EntityCollectionAt,
    title="Entity collection",
    description="A collection's menu, seen from an entity: this app's commands and other apps' batch "
    "work on its members (submit all to the farm, open all in Blender...)",
)
view_menu = app.action_context(
    "view_menu",
    kind="menu",
    item=EntityViewAt,
    title="Entity view",
    description="A view's menu, seen from an entity: Make collection, Add to collection, and other apps' "
    "batch work on the entities it gives",
)
member_menu = app.action_context(
    "member_menu",
    kind="menu",
    item=MemberAt,
    title="Entity collection member",
    description="The menu of a collection's member or of an entity a view gives",
)
member_entity = app.action_context(
    "member_entity",
    kind="menu",
    item=EntityRef,
    title="Entity collection member's entity",
    description="The same menu, for actions written for an entity (Show in Entity Browser, Browse "
    "Files): they follow the member's own actions",
)


# -- what pages follow ---------------------------------------------------------------------------------


@dataclass
class State:
    """Counts what may change the shown collections and views; open pages follow it."""

    changes: int = 0


state = State()


class ViewLayout(BaseModel):
    """This user's columns and grouping of one view (columns as JSON); None: the view's own
    (its default)."""

    columns: list[dict[str, Any]] | None = None
    group_by: list[dict[str, Any]] | None = None


class ViewLayouts(BaseModel):
    """This user's layout of each view (view id -> layout); a view not here is shown as the
    view says."""

    views: dict[str, ViewLayout] = Field(default_factory=dict[str, ViewLayout])
    show_sources: bool = False  # each inherited cell says where its value comes from


layouts = app.document("view_layouts", ViewLayouts)


@layouts.on_change
def layouts_changed(_value: ViewLayouts) -> None:
    """Changed on another machine: open views follow."""
    state.changes += 1


class MemberDisplay(BaseModel):
    """How this user names a collection's members: their path, code or name."""

    label: Literal["path", "code", "name"] = "code"


member_display = app.document("member_display", MemberDisplay)


@member_display.on_change
def member_display_changed(_value: MemberDisplay) -> None:
    state.changes += 1


STREAMS = (
    "entity_collections.EntityCollection",
    "entity_collections.Level",
    "entity_collections.EntityView",
    "entities.Entity",  # views follow the tree; members are renamed, archived, moved
    "settings.Value",  # views' settings columns
)


@app.on_org_events(*STREAMS)
def org_changed(_events: list[Any]) -> None:
    _cache.clear()
    state.changes += 1


@app.on_context_change
def context_changed(_entity: Any) -> None:
    state.changes += 1


# -- the services (cached) -------------------------------------------------------------------------------

_cache: dict[tuple[str, str, str], Any] = {}  # (kind, id, entity) -> the org's answer


class CachedCollections(EntityCollections):
    """Contents cached per (collection, entity) until the org's events change them."""

    def _contents(self, collection_id: str, at: Any) -> CollectionContents:
        key = ("collection", collection_id, at if isinstance(at, str) else at.id)
        if key not in _cache:
            _cache[key] = super()._contents(collection_id, at)
        return _cache[key]

    def _send(self, ref: Any, at: str, operations: list[dict[str, Any]]) -> Any:
        result = super()._send(ref, at, operations)
        _cache.clear()  # the events follow; this caller reads its writes at once
        return result


class CachedViews(EntityViews):
    """View contents cached per (view, entity) until the org's events change them."""

    def get(self, ref: Any, *, at: Any) -> Any:
        from tgzr.libs.entity_collections import EntityViewContents

        key = ("view", ref.id, at if isinstance(at, str) else at.id)
        if key not in _cache:
            _cache[key] = super().get(ref, at=at).explain
        raw: ViewContents = _cache[key]
        return EntityViewContents(ref, raw)


def _session() -> Any:
    session = app.context.session
    if session is None:
        raise EntityCollectionError("not signed in to the org")
    return session


_apis: dict[str, Any] = {}


def collections() -> CachedCollections:
    """The client's collections over the current session."""
    session = _session()
    api = _apis.get("collections")
    if api is None or api.session is not session:
        api = _apis["collections"] = CachedCollections(session)
    return api


def views() -> CachedViews:
    session = _session()
    api = _apis.get("views")
    if api is None or api.session is not session:
        api = _apis["views"] = CachedViews(session)
    return api


class ClientEntityCollectionsService(EntityCollectionsService):
    def collections(self) -> EntityCollections:
        return collections()


class ClientEntityViewsService(EntityViewsService):
    def views(self) -> EntityViews:
        return views()


app.provide(EntityCollectionsService, ClientEntityCollectionsService, priority=ServicePriority.DEFAULT)
app.provide(EntityViewsService, ClientEntityViewsService, priority=ServicePriority.DEFAULT)


# -- helpers ----------------------------------------------------------------------------------------------


def collection_url(collection_id: str, at: str) -> str:
    return app.url(f"/collection/{collection_id}?at={at}")


def view_url(view_id: str, at: str) -> str:
    return app.url(f"/view/{view_id}?at={at}")


def entity_ref(entity_id: str) -> EntityRef:
    """An entity's ref with its readable path (blocking)."""
    rows = _session().query(entities.path, {"id": entity_id})
    if not rows:
        raise EntityCollectionError(f"no entity {entity_id} (or you may not read it)")
    return EntityRef.from_path(rows)


async def send(what: str, call: Callable[[], Any]) -> Any:
    """Run an org command: its result (True when it gives none, as ``set_columns``); a refusal
    is told, not raised (None)."""
    try:
        result = await io(call)
        return True if result is None else result
    except Exception as e:  # noqa: BLE001 - told to the user (a refusal, the org down)
        ui.notify(f"{what}: {e}", type="negative", multi_line=True)
        return None


def origin(source: Any, at: str) -> str:
    """Where a value comes from, in words."""
    if source is None:
        return "default"
    if source.level == at:
        return "set here"
    return f"from {source.label}"
