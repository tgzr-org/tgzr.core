"""The ``apps_drawer`` app: what it lists, the favorites (a user document) and its actions.

An entry is an app or a widget, named by its **key**: ``app:<name>``, or the widget's id
(``widget:<app>:<name>``). Widgets are always shown with their default options and size, so a
widget made for an item (it declares ``item=``: an entity's tile...) is not listed.

Two action contexts, both in the list and in the favorites: ``apps_drawer.app_menu`` (item: the
:class:`~tgzr.edge.nice_client.apps.NiceApp`) and ``apps_drawer.widget_menu`` (item: the
widget's id, a str). Other apps add their actions there.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from pydantic import BaseModel
from tgzr.edge.nice_client.actions import ActionContextInfo, ActionCtx, ActionResult
from tgzr.edge.nice_client.apps import NiceApp, WidgetInfo, parse_widget_id
from tgzr.edge.nice_client.user_documents import DocumentInvalid

log = logging.getLogger("tgzr.edge.nice_apps.apps_drawer")

app = NiceApp(
    "apps_drawer",
    title="App Drawer",
    description="Every app and widget, and your favorites.",
    icon="apps",
    client_api=">=4,<5",
)

APP_PREFIX = "app:"
DRAWER = app.widget_id("drawer")  # declared in views.py
NOT_LISTED = {"apps"}  # the client's builtin page of apps: this app's list replaces it


class Favorites(BaseModel):
    """The ``favorites`` user document: the entries' keys, in the user's order."""

    items: list[str] = []


class PanelState(BaseModel):
    """The ``panel`` user document: how the right drawer's tab is shown."""

    list_collapsed: bool = False  # the list of apps and widgets, and its search


favorites = app.document("favorites", Favorites)
panel_state = app.document("panel", PanelState)

app_menu = app.action_context("app_menu", kind="menu", item=NiceApp, title="An app of the App Drawer")
widget_menu = app.action_context(
    "widget_menu", kind="menu", item=str, title="A widget of the App Drawer", description="The item is the widget's id"
)


# -- entries --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    key: str
    title: str
    icon: str
    description: str
    source: str  # a widget's app title
    target: NiceApp | WidgetInfo

    @property
    def context(self) -> ActionContextInfo:
        return app_menu if isinstance(self.target, NiceApp) else widget_menu

    @property
    def item(self) -> NiceApp | str:
        """What the actions get."""
        return self.target if isinstance(self.target, NiceApp) else self.key

    def matches(self, text: str) -> bool:
        """Every word of ``text`` is in the title, the description or the widget's app."""
        where = f"{self.title} {self.description} {self.source}".casefold()
        return all(word in where for word in text.casefold().split())


def entries() -> list[Entry]:
    """The apps with a page, then the widgets that need no settings, each by title."""
    manager = app.context.manager
    apps = [
        Entry(APP_PREFIX + a.name, a.title, a.icon, a.description, "", a)
        for a in manager.with_main_page()
        if a.name not in NOT_LISTED
    ]
    widgets = [
        Entry(wid, info.title, info.icon, info.description, manager.get_app(parse_widget_id(wid)[0]).title, info)
        for wid, info in manager.all_widgets()
        if info.item is None
    ]

    def by_title(e: Entry) -> tuple[str, str]:
        return e.title.casefold(), e.key

    return sorted(apps, key=by_title) + sorted(widgets, key=by_title)


# -- favorites ------------------------------------------------------------------------------

# Called with the keys that became, or are no longer, favorites (none: only the order changed).
_followers: list[Callable[[set[str]], bool]] = []


def follow(fn: Callable[[set[str]], bool]) -> None:
    """Call ``fn`` when the favorites change, until it returns False (what it draws is gone)."""
    _followers.append(fn)


def _changed(keys: set[str]) -> None:
    _followers[:] = [fn for fn in _followers if fn(keys)]


def current() -> tuple[list[str], str | None]:
    """The favorites' keys, and why the stored ones cannot be used, if they cannot."""
    try:
        return favorites.load().items, None
    except DocumentInvalid as e:
        log.warning("app drawer: the favorites cannot be used: %s", e)
        return [], str(e)


def _save(new: list[str], old: list[str]) -> None:
    favorites.save(Favorites(items=new))
    _changed(set(new) ^ set(old))


def set_favorite(key: str, favorite: bool) -> str | None:
    """Add a favorite (last) or remove it; why it cannot be done, if it cannot."""
    items, error = current()
    if error:
        return f"Your favorites cannot be changed: {error}"
    if favorite != (key in items):
        _save([*items, key] if favorite else [k for k in items if k != key], items)
    return None


def reordered(items: list[str], shown: Iterable[str]) -> list[str]:
    """``items`` with the ``shown`` ones in that order. The others (not installed on this
    machine) keep their places."""
    order = [k for k in shown if k in items]
    moved = set(order)
    rest = iter(order)
    return [next(rest) if k in moved else k for k in items]


def reorder(shown: Iterable[str]) -> None:
    items, error = current()
    if error is None:
        _save(reordered(items, shown), items)


def start_again() -> None:
    """Drop favorites that cannot be read."""
    favorites.delete()
    _changed({e.key for e in entries()})


@favorites.on_change
def changed_elsewhere(value: Favorites) -> None:
    """Another machine changed them."""
    _changed({e.key for e in entries()})


def list_collapsed() -> bool:
    try:
        return panel_state.load().list_collapsed
    except DocumentInvalid as e:
        log.warning("app drawer: the panel's state cannot be used: %s", e)
        return False


# -- actions --------------------------------------------------------------------------------


INSIDE_ITSELF = "The App Drawer cannot be inside itself"


def _key(ctx: ActionCtx) -> str:
    return APP_PREFIX + ctx.item.name if isinstance(ctx.item, NiceApp) else ctx.item


@app.action(
    "add_favorite",
    title="Add to favorites",
    icon="star",
    contexts=[app_menu.full_name, widget_menu.full_name],
    order=200,
    when=lambda ctx: _key(ctx) not in current()[0],
    enabled=lambda ctx: INSIDE_ITSELF if _key(ctx) == DRAWER else True,
)
def add_favorite(ctx: ActionCtx) -> ActionResult | None:
    error = set_favorite(_key(ctx), True)
    return ActionResult.notify(error, type="warning") if error else None


@app.action(
    "remove_favorite",
    title="Remove from favorites",
    icon="delete_outline",
    contexts=[app_menu.full_name, widget_menu.full_name],
    order=200,
    when=lambda ctx: _key(ctx) in current()[0],
)
def remove_favorite(ctx: ActionCtx) -> ActionResult | None:
    error = set_favorite(_key(ctx), False)
    return ActionResult.notify(error, type="warning") if error else None
