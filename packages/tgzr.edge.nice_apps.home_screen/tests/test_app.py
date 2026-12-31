"""The app as the client loads it, with NiceGUI's user simulation.

The test page stands in for the client's shell: the apps' routes in
``ui.sub_pages``, with the home's header menu above them. The example app is
loaded too, for its widgets and as an app to open.
"""

from __future__ import annotations

import asyncio
import dataclasses
from importlib.metadata import EntryPoint, entry_points

import pytest
from nicegui import ui
from nicegui.testing import User
from pydantic import BaseModel
from tgzr.edge.nice_apps.home_screen import app as home_app
from tgzr.edge.nice_apps.home_screen import model, welcome
from tgzr.edge.nice_apps.home_screen.app import home_screens, state
from tgzr.edge.nice_apps.home_screen.home_page import pages
from tgzr.edge.nice_apps.home_screen.model import DOCK, HomeScreens
from tgzr.edge.nice_client.actions import ActionCtx, run_action
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, LoadedPlugin, load_plugins

EP = EntryPoint("home_screen", "tgzr.edge.nice_apps.home_screen:HomeScreenPlugin", ENTRY_POINT_GROUP)
EXAMPLE = EntryPoint("example", "tgzr.edge.nice_apps.example:ExamplePlugin", ENTRY_POINT_GROUP)
CLOCK = "widget:example:clock"


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "home_screen"]
    assert declared == ["tgzr.edge.nice_apps.home_screen:HomeScreenPlugin"]


def test_the_client_accepts_it_and_it_is_the_launcher():
    manager = NiceAppManager(load_plugins([EP]))
    assert manager.report.refused == []
    manager.setup(org_url="https://org.test")
    assert manager.report.refused == []
    assert manager.shell.launcher_name == "home_screen"
    assert list(home_app.pages) == ["/", "/preferences"]
    assert manager.widget_info("widget:home_screen:app").title == "App shortcut"


@pytest.fixture
async def manager() -> NiceAppManager:
    state.last_screen = None
    state.local_path = None
    state.pending_edit.clear()
    manager = NiceAppManager(load_plugins([EP, EXAMPLE]))
    manager.setup(org_url="https://org.test")
    await manager.startup()

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            menu.clear()
            with menu:
                await manager.render_header_menu(app)
            return True

        menu = ui.column().mark("menu")
        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    return manager


def page():
    [p] = [p for p in pages.values() if p.alive]
    return p


def saved() -> HomeScreens:
    return home_screens.load()


async def test_first_run_shows_a_shortcut_per_app(user: User, manager):
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-shortcut-example")
    await user.should_see(marker="home-shortcut-manage")
    await user.should_see(marker="home-dots")
    shortcuts = [p.options["app"] for p in page().doc.screens[0].placements]
    assert shortcuts == ["example", "manage"]  # Manage after the installed apps
    await user.should_not_see(marker="home-toolbar")
    # The dock: help at the left, the clock in the center, the preferences at the right.
    await user.should_see(marker="home-help")
    await user.should_see(marker="home-welcome")  # the clock, showing the welcome until clicked
    await user.should_see(marker="home-preferences-shortcut")
    assert [(p.widget, p.col) for p in page().doc.dock] == [
        ("widget:home_screen:help", 0),
        ("widget:home_screen:clock", 3),
        ("widget:home_screen:preferences", 7),
    ]
    assert not home_screens.exists()  # the default layout is not saved until a change


async def test_the_help_widget_and_the_header_menu_open_the_help(user: User, manager):
    await user.open("/apps/home_screen")
    user.find(marker="home-help").click()
    await user.should_see(marker="home-help-dialog")
    await user.should_see("Edit the home screen")
    user.find(marker="home-help-close").click()
    # The header menu opens it too (a second dialog: the simulation does not send "hide").
    user.find(marker="home-menu-help").click()
    await user.should_see(marker="home-help-dialog")
    assert len(user.find(marker="home-help-dialog").elements) == 2


async def test_the_preferences_widget_opens_the_preferences(user: User, manager):
    await user.open("/apps/home_screen")
    user.find(marker="home-preferences-shortcut").click()
    await user.should_see("Home screen preferences")
    await user.should_see(marker="home-preferences-columns")


async def test_the_clock_shows_the_seconds_and_the_date_unless_turned_off(user: User, manager):
    doc = HomeScreens(show_welcome=False, screens=[model.Screen(id="s1")])
    doc, p = model.place(doc, "s1", "widget:home_screen:clock", 0, 0, (2, 1))
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    [face] = user.find(marker="home-clock").elements
    assert (face.props["seconds"], face.props["date"]) == (True, True)
    page().set_editing(True)
    await user.should_see(marker="home-toolbar")
    user.find(marker=f"home-edit-{p.id}").click()
    await user.should_see(marker="home-edit-options")
    user.find("Seconds").elements.pop().value = False
    user.find("Date").elements.pop().value = False
    user.find(marker="home-edit-save").click()
    await user.should_not_see(marker="home-edit-save")
    assert saved().find(p.id)[1].options == {"seconds": False, "date": False}
    [face] = user.find(marker="home-clock").elements
    assert (face.props["seconds"], face.props["date"]) == (False, False)


async def test_an_open_home_screen_sends_the_browser_nothing(user: User, manager, monkeypatch):
    """Any update makes the browser build the whole page again: one per second fills its memory."""
    home_screens.save(HomeScreens(show_welcome=False))
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-clock")
    await asyncio.sleep(1.5)  # what the page still draws once
    sent: list[str] = []
    outbox = user.client.outbox
    monkeypatch.setattr(outbox, "enqueue_update", lambda element: sent.append(repr(element)[:80]))
    await asyncio.sleep(2.5)
    assert sent == []


@pytest.fixture
def effects(monkeypatch) -> list[tuple[str, tuple]]:
    """The juice effects the page asked the browser for, in order."""
    from tgzr.libs.nice.tools.juice import Juice

    calls: list[tuple[str, tuple]] = []
    monkeypatch.setattr(Juice, "run_method", lambda self, name, *args, **kwargs: calls.append((name, args)))
    monkeypatch.setattr(welcome, "DIALOG_DELAY", 0.05)
    return calls


async def test_the_welcome_celebrates_and_stays_until_every_step_is_ticked(user: User, manager, effects):
    await user.open("/apps/home_screen")
    await user.should_see("Welcome!")  # no session in the tests: no name to greet
    await user.should_not_see(marker="home-clock")
    user.find(marker="home-welcome").click()
    assert [name for name, _ in effects] == ["squash", "wave", "fireworks"]
    assert effects[1][1][1] == "[data-tile]"  # the wave goes through the home's tiles
    await user.should_see(marker="home-welcome-dialog")
    await user.should_see("Welcome")  # no session: no org name
    await user.should_see("0 of 5 done")
    await user.should_see(marker="home-welcome")  # still the welcome on the clock
    # A tick is saved at once, without redrawing the home page, and celebrated.
    effects.clear()
    user.find(marker="home-welcome-check-theme").elements.pop().value = True
    await user.should_see("1 of 5 done")
    assert saved().welcome_steps == ["theme"] and saved().show_welcome is True
    assert [name for name, _ in effects] == ["bounce", "hop", "burst"]
    # Unticking is saved too, without an effect.
    effects.clear()
    user.find(marker="home-welcome-check-theme").elements.pop().value = False
    await user.should_see("0 of 5 done")
    assert saved().welcome_steps == [] and effects == []
    # The last step: fireworks, the welcome goes off and the clock shows the time.
    for step in welcome.STEPS:
        effects.clear()
        user.find(marker=f"home-welcome-check-{step.id}").elements.pop().value = True
    await user.should_see("5 of 5 done")
    assert [name for name, _ in effects] == ["bounce", "fireworks"]
    assert saved().show_welcome is False
    assert sorted(saved().welcome_steps) == sorted(s.id for s in welcome.STEPS)
    await user.should_see(marker="home-clock", retries=30)  # the home page follows the change (1 s timer)


async def test_the_welcome_widget_celebrates_and_opens_getting_started(user: User, manager, effects):
    doc = HomeScreens(show_welcome=False, screens=[model.Screen(id="s1")])
    doc, _ = model.place(doc, "s1", "widget:home_screen:welcome", 0, 0, (1, 1))
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-welcome-widget")
    user.find(marker="home-welcome-widget").click()
    assert [name for name, _ in effects] == ["squash", "wave", "fireworks"]
    await user.should_see(marker="home-welcome-dialog")
    await user.should_see("Tell everyone how TGZR rocks ✨")
    # Done from the widget while the welcome is off: the fireworks, the welcome stays off.
    for step in welcome.STEPS:
        effects.clear()
        user.find(marker=f"home-welcome-check-{step.id}").elements.pop().value = True
    assert [name for name, _ in effects] == ["bounce", "fireworks"]
    assert saved().show_welcome is False


async def test_the_preferences_switch_shows_the_welcome_again(user: User, manager, effects):
    home_screens.save(HomeScreens(show_welcome=False, welcome_steps=["hub"]))
    await user.open("/apps/home_screen/preferences")
    switch = user.find(marker="home-preferences-welcome").elements.pop()
    assert switch.value is False
    switch.value = True
    assert saved().show_welcome is True and saved().welcome_steps == ["hub"]  # the ticks are kept
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-welcome")
    user.find(marker="home-welcome").click()
    await user.should_see(marker="home-welcome-dialog")
    assert user.find(marker="home-welcome-check-hub").elements.pop().value is True
    await user.should_see("1 of 5 done")


async def test_the_picker_searches_the_apps_and_the_widgets(user: User, manager):
    await user.open("/apps/home_screen")
    user.find(marker="home-menu-edit").click()
    await user.should_see(marker="home-toolbar")
    user.find(marker="home-cell-screen-3-0").click()
    await user.should_see(marker="home-pick-app-example")
    await user.should_see(marker=f"home-pick-{CLOCK}")
    await user.should_not_see(marker="home-picker-nothing")
    [search] = user.find(marker="home-picker-search").elements

    search.value = "CLOCK example"  # the title and the app, in any case and order
    await user.should_see(marker=f"home-pick-{CLOCK}")
    await user.should_not_see(marker="home-pick-widget:home_screen:clock")
    await user.should_not_see(marker="home-pick-app-example")
    search.value = "no such thing"
    await user.should_see(marker="home-picker-nothing")
    await user.should_not_see(marker=f"home-pick-{CLOCK}")
    search.value = None  # cleared
    await user.should_see(marker="home-pick-app-example")

    user.find(marker="home-picker-close").click()
    await user.should_not_see(marker="home-picker")
    assert not home_screens.exists()  # nothing was added


async def test_edit_mode_add_edit_move_delete_undo(user: User, manager):
    await user.open("/apps/home_screen")
    user.find(marker="home-menu-edit").click()
    await user.should_see(marker="home-toolbar")
    # A free cell: the picker, then the example's clock (2x1 by default).
    user.find(marker="home-cell-screen-3-0").click()
    await user.should_see(marker=f"home-pick-{CLOCK}")
    user.find(marker=f"home-pick-{CLOCK}").click()
    await user.should_see(marker="example-clock")
    screen = saved().screens[0]
    [clock] = [p for p in screen.placements if p.widget == CLOCK]
    assert (clock.col, clock.row, clock.col_span, clock.row_span) == (3, 0, 2, 1)

    # Its span, from the Edit dialog.
    user.find(marker=f"home-edit-{clock.id}").click()
    await user.should_see(marker="home-edit-save")
    user.find(marker="home-edit-rows").elements.pop().value = 2
    user.find(marker="home-edit-save").click()
    await user.should_see(marker=f"home-tile-{clock.id}")
    assert saved().find(clock.id)[1].row_span == 2

    # Dragged (the browser's event) to the dock; a refused drop is notified.
    user.find(marker="home-area").trigger("tile_drop", {"id": clock.id, "grid": screen.id, "col": 0, "row": 0})
    await user.should_see("These cells are taken by another widget.")
    user.find(marker="home-area").trigger("tile_drop", {"id": clock.id, "grid": DOCK, "col": 1, "row": 0})
    await user.should_see(marker="home-grid-dock")
    grid, moved = saved().find(clock.id)
    assert grid == DOCK and (moved.col, moved.row_span) == (1, 1)

    # Deleted, then back with Undo; Done leaves the edit mode.
    user.find(marker=f"home-delete-{clock.id}").click()
    await user.should_not_see(marker=f"home-tile-{clock.id}")
    user.find(marker="home-undo").click()
    await user.should_see(marker=f"home-tile-{clock.id}")
    assert saved().find(clock.id)[0] == DOCK
    user.find(marker="home-area").trigger("escape")
    await user.should_not_see(marker="home-toolbar")


async def test_widget_options_are_edited_with_their_model(user: User, manager):
    doc = HomeScreens(screens=[model.Screen(id="s1")])
    doc, p = model.place(doc, "s1", "widget:example:latest_notes", 0, 0, (2, 2))
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    await user.should_see(marker="example-latest-notes")
    page().set_editing(True)
    await user.should_see(marker="home-toolbar")
    user.find(marker=f"home-edit-{p.id}").click()
    await user.should_see(marker="home-edit-options")
    user.find("Limit").elements.pop().value = 7
    user.find(marker="home-edit-save").click()
    await user.should_not_see(marker="home-edit-save")
    assert saved().find(p.id)[1].options == {"limit": 7}


async def test_missing_and_failing_widgets_keep_their_place(user: User, manager):
    doc = HomeScreens(screens=[model.Screen(id="s1")])
    doc, missing = model.place(doc, "s1", "widget:nobody:thing", 0, 0)
    doc, bad = model.place(doc, "s1", "widget:example:latest_notes", 2, 0, (2, 2), {"limit": "many"})
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    await user.should_see(marker=f"home-missing-{missing.id}")
    await user.should_see(marker=f"home-failed-{bad.id}")
    assert len(saved().screens[0].placements) == 2


async def test_screens_dots_swipe_and_the_last_screen(user: User, manager):
    doc = HomeScreens(screens=[model.Screen(id="s1", title="One"), model.Screen(id="s2", title="Two")])
    doc, p = model.place(doc, "s2", CLOCK, 0, 0, (2, 1))
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    await user.should_not_see(marker="example-clock")
    user.find(marker="home-dot-s2").click()
    await user.should_see(marker="example-clock")
    assert state.last_screen == "s2"
    user.find(marker="home-area").trigger("swipe", {"direction": -1})
    await user.should_not_see(marker="example-clock")
    user.find(marker="home-area").trigger("swipe", {"direction": -1})  # already the first
    assert page().screen_id == "s1"


async def test_move_to_another_screen_and_add_screen(user: User, manager):
    doc = HomeScreens(screens=[model.Screen(id="s1"), model.Screen(id="s2")])
    doc, p = model.place(doc, "s1", CLOCK, 0, 0, (2, 1))
    home_screens.save(doc)
    await user.open("/apps/home_screen")
    page().set_editing(True)
    await user.should_see(marker="home-toolbar")
    user.find(marker=f"home-move-{p.id}").click()
    await user.should_see(marker="home-move-ok")
    user.find(marker="home-move-target").elements.pop().value = "s2"
    user.find(marker="home-move-ok").click()
    await user.should_not_see(marker="example-clock")
    assert saved().find(p.id)[0] == "s2"
    user.find(marker="home-add-screen").click()
    await user.should_see("Editing the home screen: Screen 3")
    assert [s.title for s in saved().screens][-1] == "Screen 3"


async def test_a_change_from_elsewhere_rebuilds_the_page(user: User, manager):
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-shortcut-example")
    doc = HomeScreens(screens=[model.Screen(id="s1")])
    doc, _ = model.place(doc, "s1", CLOCK, 0, 0, (2, 1))
    home_screens.save(doc)
    state.revision += 1  # what on_change does when the org brings a change
    await user.should_see(marker="example-clock")
    await user.should_not_see(marker="home-shortcut-example")


def _has_tooltip(element: ui.element) -> bool:
    return any(isinstance(e, ui.tooltip) for e in element.descendants())


async def test_app_shortcuts_tooltips_follow_the_preference(user: User, manager):
    await user.open("/apps/home_screen")  # the default layout has a shortcut to each app
    await user.should_see(marker="home-shortcut-example")
    assert _has_tooltip(user.find(marker="home-shortcut-example").elements.pop())  # on by default
    home_screens.save(HomeScreens(shortcut_tooltips=False))
    await user.open("/apps/home_screen")
    await user.should_see(marker="home-shortcut-example")
    assert not _has_tooltip(user.find(marker="home-shortcut-example").elements.pop())


async def test_preferences_screens_and_grid_sizes(user: User, manager):
    doc = HomeScreens(screens=[model.Screen(id="s1", title="One")])
    doc, _ = model.place(doc, "s1", CLOCK, 6, 0, (2, 1))
    home_screens.save(doc)
    await user.open("/apps/home_screen/preferences")
    await user.should_see(marker="home-preferences-screen-s1")
    assert not user.find(marker="home-preferences-delete-s1").elements.pop().enabled  # the last one

    user.find(marker="home-preferences-add").click()
    await user.should_see("Screen 2")
    [s1, s2] = saved().screens
    user.find(marker=f"home-preferences-title-{s2.id}").type("Work").trigger("keydown.enter")
    await user.should_see("1 widget(s)")
    assert saved().screens[1].title == "Screen 2Work"

    user.find(marker="home-preferences-columns").elements.pop().value = 6
    user.find(marker="home-preferences-apply").click()
    await user.should_see("Move or delete these widgets first")
    assert saved().columns == 8
    user.find(marker="home-preferences-rows").elements.pop().value = 3
    user.find(marker="home-preferences-columns").elements.pop().value = 10
    user.find(marker="home-preferences-apply").click()
    await user.should_see(marker="home-preferences-screen-s1")
    assert (saved().columns, saved().rows) == (10, 3)

    user.find(marker="home-preferences-opacity").trigger("change", 40)
    await user.should_see(marker="home-preferences-screen-s1")
    assert saved().tile_opacity == 0.4
    user.find(marker="home-preferences-dock-opacity").trigger("change", 30)
    await user.should_see(marker="home-preferences-screen-s1")
    user.find(marker="home-preferences-dock-height").trigger("change", 136)
    await user.should_see(marker="home-preferences-screen-s1")
    assert (saved().dock_opacity, saved().dock_height) == (0.3, 136)
    user.find(marker="home-preferences-size").trigger("change", 150)
    await user.should_see(marker="home-preferences-screen-s1")
    assert saved().size == 150
    user.find(marker="home-preferences-dock-chrome").elements.pop().value = True
    await user.should_see(marker="home-preferences-screen-s1")
    assert saved().dock_chrome
    await user.open("/apps/home_screen")
    background = user.find(marker="home-dock-background").elements.pop()
    assert "tgzr-chrome" in background.classes and "rounded-borders" in background.classes
    await user.open("/apps/home_screen/preferences")
    user.find(marker="home-preferences-shortcut-tooltips").elements.pop().value = False
    await user.should_see(marker="home-preferences-screen-s1")
    assert not saved().shortcut_tooltips

    user.find(marker="home-preferences-delete-s1").click()
    await user.should_see(marker="home-preferences-delete-ok")
    user.find(marker="home-preferences-delete-ok").click()
    await user.should_not_see(marker="home-preferences-screen-s1")
    assert [s.id for s in saved().screens] == [s2.id]

    user.find(marker="home-preferences-revert").click()
    await user.should_see("Back to the default home screen")
    assert not home_screens.exists()


async def test_the_header_menu_enters_edit_mode_from_another_page(user: User, manager):
    await user.open("/apps/home_screen/preferences")
    user.find(marker="home-menu-edit").click()
    await user.should_see(marker="home-toolbar")


def test_the_shell_layout():
    layout = home_app.layout
    assert (layout.header.open, layout.header.toggle) == (
        True,
        True,
    )  # the header holds the context picker (client API 3)
    assert (layout.left_drawer.open, layout.left_drawer.toggle) == (False, False)


async def test_the_context_widget(user: User):
    """Client API 3: the home's Context widget shows the picked entity."""
    from nc_helpers import client_runtime
    from tgzr.edge.nice_client.context import EntityRef

    rt = client_runtime("https://org.test", None, plugins=[home_app])

    @ui.page("/w")
    def page() -> None:
        home_app.render_widget("widget:home_screen:context")

    await user.open("/w")
    await user.should_see("No context", marker="home-context-label")
    rt.context.set(EntityRef("e1", "shot", "SH010", "PX / SH010"))
    await user.should_see("shot: PX / SH010", marker="home-context-label")


# -- Add to Home Screen (client API 3.3) -----------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Shot:
    code: str


class ShotTile(BaseModel):
    code: str = ""


def _offering_app() -> NiceApp:
    """An app offering a 2x1 shot tile in its shot menu (not in its other menu)."""
    offering = NiceApp("offering", client_api=">=4,<5")
    offering.action_context("shot_menu", kind="menu", item=Shot)
    offering.action_context("other_menu", kind="menu", item=Shot)

    @offering.widget(
        "shot",
        title="Shot",
        size=(2, 1),
        max_size=(4, 4),
        options=ShotTile,
        item=Shot,
        offered_in=["offering.shot_menu"],
        options_for=lambda shot: ShotTile(code=shot.code),
    )
    def shot_tile(options: ShotTile) -> None:
        ui.label(options.code).mark(f"shot-tile-{options.code}")

    return offering


async def test_add_to_home_screen_adds_an_offered_widget_to_the_current_screen(user: User):
    state.last_screen = None
    state.local_path = None
    report = load_plugins([EP])
    report = dataclasses.replace(report, loaded=[*report.loaded, LoadedPlugin(_offering_app(), "test", "test", "0")])
    manager = NiceAppManager(report)
    manager.setup(org_url="https://org.test")
    assert manager.report.refused == []
    registry = manager.actions
    action = registry.get("home_screen.add_to_home_screen")
    shot = Shot("SH010")
    for context, offered in (("offering.shot_menu", True), ("offering.other_menu", False)):
        ctx = ActionCtx(None, registry.context(context), shot)
        assert registry.applies(action, ctx) is offered
    home_screens.save(HomeScreens(screens=[model.Screen(id="s1"), model.Screen(id="s2", title="Two")]))
    state.last_screen = "s2"  # the screen this machine shows
    result = await run_action(manager, "home_screen.add_to_home_screen", context="offering.shot_menu", item=shot)
    assert result is not None and result.message == "Shot added to screen 'Two'"
    [p] = saved().screen("s2").placements
    assert (p.widget, p.options, p.col_span, p.row_span) == ("widget:offering:shot", {"code": "SH010"}, 2, 1)
    assert saved().screen("s1").placements == []
