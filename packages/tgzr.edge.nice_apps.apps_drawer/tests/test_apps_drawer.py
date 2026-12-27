"""The app as the client loads it, with NiceGUI's user simulation: a test page draws its right
panel (or its widget) as the client's shell does. The home screen is loaded too, for its action."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points

import pytest
from nicegui import ui
from nicegui.testing import User
from pydantic import BaseModel
from tgzr.edge.nice_apps.apps_drawer.app import (
    DRAWER,
    Favorites,
    app,
    current,
    entries,
    favorites,
    panel_state,
    reordered,
)
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.app import home_screens
from tgzr.edge.nice_apps.home_screen.app import state as home_state
from tgzr.edge.nice_client.actions import ActionCtx, run_action
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, LoadedPlugin, load_plugins
from tgzr.libs.nice.data.sortable import Sortable

EP = EntryPoint("apps_drawer", "tgzr.edge.nice_apps.apps_drawer:AppsDrawerPlugin", ENTRY_POINT_GROUP)
HOME = EntryPoint("home_screen", "tgzr.edge.nice_apps.home_screen:HomeScreenPlugin", ENTRY_POINT_GROUP)
BOARD = "widget:shots:board"


@dataclass
class Shot:
    code: str


class ShotOptions(BaseModel):
    code: str = ""


def _shots() -> NiceApp:
    shots = NiceApp("shots", title="Shots", description="Follow the shots", icon="movie")
    shots.page("/")(lambda: ui.label("the shots page"))
    shots.widget("board", title="Board", size=(2, 1))(lambda: ui.label("live board"))
    shots.widget("broken", title="Broken")(lambda: 1 / 0)
    shots.widget(
        "shot",
        title="One shot",
        options=ShotOptions,
        item=Shot,
        offered_in=["shots.menu"],
        options_for=lambda s: ShotOptions(code=s.code),
    )(lambda options: ui.label(options.code))
    return shots


def _manager(*eps: EntryPoint) -> NiceAppManager:
    report = load_plugins(list(eps))
    manager = NiceAppManager(
        dataclasses.replace(report, loaded=[*report.loaded, LoadedPlugin(_shots(), "test", "test", "0")])
    )
    manager.setup(org_url="https://org.test")
    assert manager.report.refused == []
    return manager


@pytest.fixture
async def manager() -> NiceAppManager:
    manager = _manager(EP, HOME)
    await manager.startup()

    @ui.page("/")
    async def root() -> None:
        with ui.tabs() as tabs:
            tab = ui.tab("apps_drawer")
        with ui.tab_panels(tabs, value=tab), ui.tab_panel(tab):
            await manager.render_right_panel(app, tab, app, "/")

    @ui.page("/widget")
    def widget() -> None:
        manager.render_widget(DRAWER)

    return manager


def _menu(user: User, marker: str) -> list[str]:
    """The actions in the menu of the element with ``marker``, in order."""
    [element] = user.find(marker=marker).elements
    menu = next(c for c in element if isinstance(c, ui.context_menu))
    return [m.removeprefix("action-menu-") for c in menu for m in c._markers if m.startswith("action-menu-")]


def test_the_entry_point_is_declared_and_the_app_has_no_page():
    assert [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "apps_drawer"] == [EP.value]
    assert app.pages == {}


def test_it_loads_without_the_home_screen_and_the_home_screen_without_it():
    alone = _manager(EP)
    assert not any(e.key.startswith("widget:home_screen") for e in entries())
    assert "home_screen.add_to_home_screen" not in [a.full_id for a in alone.actions.actions()]
    _manager(HOME)


def test_the_entries_are_the_apps_then_the_widgets_that_need_no_item(manager):
    keys = [e.key for e in entries()]
    assert keys.index("app:shots") < keys.index(BOARD)
    assert "app:home_screen" in keys and "app:manage" in keys and DRAWER in keys
    assert "app:apps" not in keys and "app:apps_drawer" not in keys
    assert "widget:shots:shot" not in keys  # made for a shot
    assert "widget:home_screen:app" not in keys  # the App shortcut: made for an app


def test_a_reorder_keeps_the_place_of_what_is_not_installed_here():
    assert reordered(["a", "gone", "b", "c"], ["c", "a", "b"]) == ["c", "gone", "a", "b"]
    assert reordered(["a", "b"], ["b", "unknown", "a"]) == ["b", "a"]
    assert reordered(["a", "b", "new"], ["b", "a"]) == ["b", "a", "new"]


async def test_the_search_filters_the_list_only(user: User, manager):
    favorites.save(Favorites(items=["app:manage"]))
    await user.open("/")
    user.find(marker="apps-drawer-search").type("follow SHOTS")
    await user.should_see(marker="apps-drawer-entry-app:shots")
    await user.should_not_see(marker="apps-drawer-entry-app:manage")
    await user.should_not_see(marker=f"apps-drawer-entry-{BOARD}")
    await user.should_see(marker="apps-drawer-favorite-app:manage")
    user.find(marker="apps-drawer-search").clear().type("zzz")
    await user.should_see(marker="apps-drawer-nothing")
    user.find(marker="apps-drawer-search").clear()
    await user.should_see(marker=f"apps-drawer-entry-{BOARD}")
    await user.should_not_see(marker="apps-drawer-nothing")


async def test_add_and_remove_a_favorite(user: User, manager):
    await user.open("/")
    await user.should_see(marker="apps-drawer-empty")
    row = f"apps-drawer-entry-{BOARD}"
    assert _menu(user, row) == ["apps_drawer.add_favorite", "home_screen.add_to_home_screen"]
    for key in ("app:shots", BOARD):
        [element] = user.find(marker=f"apps-drawer-entry-{key}").elements
        menu = next(c for c in element if isinstance(c, ui.context_menu))
        interaction = user.find(kind=ui.menu_item, marker="action-menu-apps_drawer.add_favorite")
        interaction.elements = {c for c in menu if c in interaction.elements}
        interaction.click()
        await user.should_see(marker=f"apps-drawer-favorite-{key}")
    assert favorites.load().items == ["app:shots", BOARD]
    await user.should_see("live board")
    # Both the row and the tile now offer to remove it.
    for marker in (row, f"apps-drawer-favorite-{BOARD}"):
        assert _menu(user, marker) == ["apps_drawer.remove_favorite", "home_screen.add_to_home_screen"]
    await run_action(manager, "apps_drawer.remove_favorite", context="apps_drawer.widget_menu", item=BOARD)
    await user.should_not_see(marker=f"apps-drawer-favorite-{BOARD}")
    assert _menu(user, row)[0] == "apps_drawer.add_favorite"


async def test_dragging_a_favorite_saves_the_order(user: User, manager):
    favorites.save(Favorites(items=["app:shots", "app:not_here", "app:manage", BOARD]))
    await user.open("/")
    [grid] = user.find(marker="apps-drawer-grid").elements
    assert isinstance(grid, Sortable)
    tiles = list(grid)
    grid._handle_sortend(
        type(
            "E",
            (),
            {"args": {"item_id": tiles[2].id, "from_id": grid.id, "to_id": grid.id, "old_index": 2, "new_index": 0}},
        )()  # type: ignore[arg-type]  # fmt: skip
    )
    assert favorites.load().items == [BOARD, "app:not_here", "app:shots", "app:manage"]
    assert user.find(marker="apps-drawer-grid").elements == {grid}  # not drawn again under the pointer


async def test_a_click_opens_the_app_or_shows_the_widget(user: User, manager):
    await user.open("/")
    user.find(marker=f"apps-drawer-entry-{BOARD}").click()
    await user.should_see(marker="apps-drawer-popup")
    await user.should_see("live board")
    user.find(marker="apps-drawer-entry-widget:shots:broken").click()
    await user.should_see(marker="apps-drawer-failed-widget:shots:broken")


async def test_the_popup_s_star_shows_and_changes_the_favorite(user: User, manager):
    await user.open("/")
    user.find(marker=f"apps-drawer-entry-{BOARD}").click()
    await user.should_see(marker="apps-drawer-star")
    [star] = user.find(marker="apps-drawer-star").elements
    assert star.props["icon"] == "star_outline"
    user.find(marker="apps-drawer-star").click()
    await user.should_see(marker=f"apps-drawer-favorite-{BOARD}")
    assert (star.props["icon"], favorites.load().items) == ("star", [BOARD])
    # Changed from a menu: the star follows.
    await run_action(manager, "apps_drawer.remove_favorite", context="apps_drawer.widget_menu", item=BOARD)
    assert star.props["icon"] == "star_outline"


async def test_the_list_collapses_and_stays_so(user: User, manager):
    favorites.save(Favorites(items=["app:shots"]))
    await user.open("/")
    user.find(marker="apps-drawer-collapse").click()
    await user.should_see(marker="apps-drawer-expand")
    await user.should_not_see(marker="apps-drawer-search")
    await user.should_not_see(marker=f"apps-drawer-entry-{BOARD}")
    await user.should_see(marker="apps-drawer-favorite-app:shots")
    await user.open("/")  # another page: still collapsed
    user.find(marker="apps-drawer-expand").click()
    await user.should_see(marker=f"apps-drawer-entry-{BOARD}")
    await user.should_not_see(marker="apps-drawer-expand")
    assert not panel_state.load().list_collapsed


async def test_the_widget_opens_the_favorites_and_cannot_be_one(user: User, manager):
    favorites.save(Favorites(items=[BOARD]))
    await user.open("/widget")
    await user.should_not_see("live board")
    [menu] = user.find(kind=ui.menu).elements
    menu.open()
    await user.should_see("live board")
    registry = manager.actions
    ctx = ActionCtx(None, registry.context("apps_drawer.widget_menu"), DRAWER)
    assert isinstance(registry.state(registry.get("apps_drawer.add_favorite"), ctx), str)


async def test_damaged_favorites_are_said_and_kept_until_started_again(user: User, manager, monkeypatch):
    from tgzr.edge.nice_client.user_documents import DocumentInvalid

    def damaged() -> Favorites:
        raise DocumentInvalid("bad file")

    monkeypatch.setattr(favorites, "load", damaged)
    await user.open("/")
    await user.should_see("Your favorites cannot be used: bad file")
    result = await run_action(manager, "apps_drawer.add_favorite", context="apps_drawer.widget_menu", item=BOARD)
    assert result is not None and result.message_type == "warning"
    monkeypatch.undo()
    user.find(marker="apps-drawer-start-again").click()
    await user.should_see(marker="apps-drawer-empty")
    assert current() == ([], None)


async def test_add_to_home_screen(manager):
    home_screens.save(model.HomeScreens(screens=[model.Screen(id="s1", title="One")]))
    home_state.last_screen = "s1"
    action = "home_screen.add_to_home_screen"
    result = await run_action(manager, action, context="apps_drawer.widget_menu", item=BOARD)
    assert result is not None and result.message == "Board added to screen 'One'"
    shots = manager.get_app("shots")
    result = await run_action(manager, action, context="apps_drawer.app_menu", item=shots)
    assert result is not None and result.message == "App shortcut added to screen 'One'"
    board, shortcut = home_screens.load().screen("s1").placements
    assert (board.widget, board.options, board.col_span, board.row_span) == (BOARD, {}, 2, 1)
    assert (shortcut.widget, shortcut.options["app"]) == ("widget:home_screen:app", "shots")
