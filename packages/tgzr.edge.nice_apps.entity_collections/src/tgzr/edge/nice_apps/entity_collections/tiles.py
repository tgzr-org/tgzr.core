"""Home screen tiles (V3-D65): a collection and a view, each seen from an entity, offered in
their menus (Add to Home Screen)."""

from __future__ import annotations

from typing import Annotated

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.libs.entity_collections import EntityCollectionAt, EntityViewAt
from tgzr.libs.nice.controls.pydantic_ui import ColorField

from .app import app, collection_url, view_url


class CollectionTile(BaseModel):
    collection_id: str = Field(default="", description="The collection")
    at: str = Field(default="", description="The entity it is seen from")
    title: str = Field(default="", description="The tile's title")
    color: Annotated[str, ColorField.Options()] = Field(default="", description="The icon's color (CSS)")


class ViewTile(BaseModel):
    view_id: str = Field(default="", description="The view")
    at: str = Field(default="", description="The entity it is seen from")
    title: str = Field(default="", description="The tile's title")
    color: Annotated[str, ColorField.Options()] = Field(default="", description="The icon's color (CSS)")


def _tile(url: str, icon: str, title: str, color: str, marker: str) -> None:
    with (
        ui.link(target=url)
        .classes("no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1")
        .style("container-type: size;")
        .mark(marker)
    ):
        shown = ui.icon(icon).classes("text-4xl")
        if color:
            shown.style(f"color: {color}")
        ui.label(title).classes("text-center").style("font-size: max(min(12cqw, 30cqh), min(12cqw, 1rem))")


def _unset(what: str) -> None:
    with (
        ui.column().classes("w-full h-full items-center justify-center gap-1 opacity-60").mark(f"ec-tile-unset-{what}")
    ):
        ui.icon("playlist_remove").classes("text-3xl")
        ui.label(f"Add it from a {what}'s menu").classes("text-xs text-center")


@app.widget(
    "collection",
    title="Entity collection",
    icon="playlist_add_check",
    description="Opens a collection, seen from an entity.",
    options=CollectionTile,
    item=EntityCollectionAt,
    offered_in=["entity_collections.collection_menu"],
    options_for=lambda item: CollectionTile(
        collection_id=item.collection.id, at=item.at.id, title=f"{item.collection.name} · {item.at.code}"
    ),
)
def collection_tile(options: CollectionTile) -> None:
    if not options.collection_id or not options.at:
        _unset("collection")
        return
    url = collection_url(options.collection_id, options.at)
    _tile(url, "playlist_add_check", options.title, options.color, f"ec-tile-collection-{options.collection_id}")


@app.widget(
    "view",
    title="Entity view",
    icon="filter_list",
    description="Opens a view's table, seen from an entity.",
    options=ViewTile,
    item=EntityViewAt,
    offered_in=["entity_collections.view_menu"],
    options_for=lambda item: ViewTile(view_id=item.view.id, at=item.at.id, title=f"{item.view.name} · {item.at.code}"),
)
def view_tile(options: ViewTile) -> None:
    if not options.view_id or not options.at:
        _unset("view")
        return
    _tile(
        view_url(options.view_id, options.at),
        "filter_list",
        options.title,
        options.color,
        f"ec-tile-view-{options.view_id}",
    )
