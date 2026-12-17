"""The Entity Browser in the client's shell, with NiceGUI's user simulation,
against a live org seeded with project PX and its tasks T1 and T2."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.status.server
import tgzr.orgs.modules.tasks.server
from nc_helpers import FakeAgent, client_runtime, until, wait_projection
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_apps.entity_browser import EntityBrowserPlugin
from tgzr.edge.nice_apps.entity_browser.app import app, current_preferences, save_preferences, preferences
from tgzr.edge.nice_apps.entity_browser.model import Preferences
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.edge.nice_client.user_documents import Stored

URL = "/apps/entity_browser"


@pytest.fixture
def first_party_modules():
    """The org's default modules, and the status module (V3-D75)."""
    return [
        tgzr.orgs.modules.directory.server.module,
        tgzr.orgs.modules.tasks.server.module,
        tgzr.orgs.modules.status.server.module,
    ]


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "entity_browser"]
    assert ep.load() is EntityBrowserPlugin
    assert EntityBrowserPlugin().get_app() is app
    assert list(app.pages) == ["/", "/preferences"] and app.documents == {"preferences": preferences}
    assert not app.layout.left_drawer.open and app.layout.left_drawer.toggle  # hidden, can be shown


def start(url: str, token: str):
    rt = client_runtime(url, token, plugins=[app], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    return rt


def stop(rt) -> None:
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


@pytest.fixture
def started(nc_live, org, issuer):
    url, ids = nc_live
    from tgzr.orgs.org.auth import system_principal

    res = org.commands.execute(
        system_principal("test"), "entities.Entity", "change_attributes", {"attributes": {"frames": 48}}, ids["T1"]
    )
    wait_projection(org, "entities.tree", res.position)
    rt = start(url, issuer.token(sub="alice"))
    yield rt, ids
    stop(rt)


async def test_columns_path_and_details(user: User, started):
    rt, ids = started
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-item-T1")  # PX's tasks in a second column
    await user.should_see(marker="eb-column-1")
    await user.should_see(marker="eb-crumb-PX")
    await user.should_see("Project", marker="eb-fact-type")
    user.find(marker="eb-item-T1").click()
    await user.should_see(marker="eb-crumb-T1")
    await user.should_see("PX / T1", marker="eb-fact-path")
    await user.should_see("48", marker="eb-attr-frames")
    await user.should_not_see(marker="eb-column-2")  # a task cannot have children: no column

    use = "action-entity_browser.use_as_context"  # an action in the details pane (V3-D58)
    await user.should_see(marker=use)
    user.find(marker=use).click()
    await until(lambda: rt.context.entity is not None and rt.context.entity.id == ids["T1"])
    assert rt.context.entity.path == "PX / T1"
    await until(lambda: not user.find(marker=use).elements.pop().enabled)  # greyed: already the context

    user.find(marker="eb-crumb-root").click()  # back to the roots: nothing selected
    await user.should_not_see(marker="eb-crumb-PX")
    await user.should_not_see(marker="eb-column-1")
    await user.should_see("Select an entity", marker="eb-details")
    [pane] = user.find(marker="eb-details").elements
    assert "tgzr-drawer" in pane.classes  # styled by the theme like the drawers


async def test_the_page_opens_on_the_entity_it_is_given(user: User, started):
    """``?entity=<id>`` (the Show in Entity Browser action): that entity, not the context."""
    rt, ids = started
    rt.context.set(EntityRef(ids["T1"], "task", "T1", "PX / T1"))
    await user.open(f"{URL}/?entity={ids['T2']}")
    await user.should_see(marker="eb-crumb-T2")
    await user.should_see("PX / T2", marker="eb-fact-path")
    assert rt.context.entity is not None and rt.context.entity.id == ids["T1"]


async def test_each_selection_is_in_the_address_and_back_returns_to_it(user: User, started):
    """Back walks the selections (not straight out of the page); ``?entity=`` empty: the roots."""
    rt, ids = started
    await user.open(f"{URL}/?entity=")  # the roots, whatever the context
    await user.should_see(marker="eb-item-PX")
    await user.should_not_see(marker="eb-crumb-PX")
    user.find(marker="eb-item-PX").click()
    await until(lambda: user.back_history[-1] == f"{URL}/?entity={ids['PX']}", timeout=10)
    await user.should_see(marker="eb-item-T1")
    user.find(marker="eb-item-T1").click()
    await until(lambda: user.back_history[-1] == f"{URL}/?entity={ids['T1']}", timeout=10)
    await user.should_see(marker="eb-crumb-T1")
    user.navigate.back()  # PX again
    await user.should_not_see(marker="eb-crumb-T1", retries=60)
    await user.should_see(marker="eb-crumb-PX")
    user.navigate.back()  # the roots
    await user.should_not_see(marker="eb-crumb-PX", retries=60)
    await user.should_see(marker="eb-item-PX")


@pytest.fixture
def default_preferences():
    """The test changes the saved preferences: back to the defaults after it."""
    yield
    save_preferences(**Preferences().model_dump())


def search_for(user: User, text: str) -> None:
    user.find(marker="eb-search").clear().type(text).trigger("keydown.enter")


async def test_search_opens_the_columns_down_to_the_result(user: User, started, default_preferences):
    await user.open(URL)
    await user.should_see(marker="eb-search")
    search_for(user, "T2")
    await user.should_see("PX / T2", marker="eb-result-T2")
    user.find(marker="eb-result-T2").click()
    await user.should_see(marker="eb-crumb-T2")
    await user.should_see(marker="eb-column-1")
    await user.should_see("PX / T2", marker="eb-fact-path")
    await user.should_see(marker="eb-result-T2")  # the results stay
    user.find(marker="eb-result-T2").click()  # the selected entity again: the details pane hides
    await user.should_not_see(marker="eb-details")
    await user.should_see(marker="eb-result-T2")
    user.find(marker="eb-search").trigger("keydown.escape")
    await user.should_not_see(marker="eb-results")


async def test_search_under_the_selected_entity(user: User, started, default_preferences):
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-crumb-PX")
    user.find(marker="eb-opt-search-under").click()
    await until(lambda: current_preferences().search_under_selected)
    search_for(user, "X")
    await user.should_see("Nothing found", marker="eb-search-count")  # not PX itself
    await user.should_see("under PX", marker="eb-search-scope")
    search_for(user, "T")
    await user.should_see(marker="eb-result-T1")
    await user.should_see(marker="eb-result-T2")
    await user.should_not_see(marker="eb-result-PX")
    user.find(marker="eb-opt-search-under").click()  # everywhere: searches again
    await user.should_not_see(marker="eb-search-scope")
    user.find(marker="eb-results-close").click()
    await user.should_not_see(marker="eb-results")


async def test_search_by_type(user: User, started):
    await user.open(URL)
    await user.should_see(marker="eb-search")
    search_for(user, "X")
    await user.should_see(marker="eb-result-PX")
    user.find(marker="eb-search-type-task").click()  # searches again
    await user.should_see("Nothing found", marker="eb-search-count")
    await user.should_see("Task", marker="eb-search-scope")
    user.find(marker="eb-search-type-any").click()
    await user.should_see(marker="eb-result-PX")


def enabled(user: User, marker: str) -> bool:
    [element] = user.find(marker=marker).elements
    return element.enabled


async def test_search_results_by_pages(user: User, started, default_preferences):
    save_preferences(search_limit=1)
    await user.open(URL)
    await user.should_see(marker="eb-search")
    search_for(user, "T")
    await user.should_see(marker="eb-result-T1")
    assert not enabled(user, "eb-results-prev") and enabled(user, "eb-results-next")
    user.find(marker="eb-results-next").click()
    await user.should_see(marker="eb-result-T2")
    await user.should_not_see(marker="eb-result-T1")
    await user.should_see("2–2", marker="eb-search-count")
    assert enabled(user, "eb-results-prev") and not enabled(user, "eb-results-next")
    user.find(marker="eb-results-prev").click()
    await user.should_see(marker="eb-result-T1")


async def test_top_bar_options_are_the_saved_preferences(user: User, started):
    await user.open(URL)
    await user.should_see(marker="eb-details")
    await user.should_not_see(marker="eb-opt-label")  # the label is chosen on the Preferences page only
    user.find(marker="eb-opt-details").click()
    await user.should_not_see(marker="eb-details")
    await until(lambda: preferences.exists() and not current_preferences().show_details)
    await user.open(f"{URL}/preferences")
    await user.should_see("Your own preferences.", marker="eb-preferences-state")
    user.find(marker="eb-preferences-revert").click()
    await user.should_see("The default preferences.", marker="eb-preferences-state")
    assert current_preferences() == Preferences()


async def test_the_context_shows_in_the_header_unless_switched_off(user: User, started, default_preferences):
    """The context chip (moved from Manage): on every page, in the accent, opens the browser."""
    rt, ids = started
    await user.open("/apps/manage/attention")  # another app's page: the header still shows it
    await user.should_see(marker="context-chip")
    chip = user.find(marker="context-chip").elements.pop()
    assert chip.text == "No context" and chip.props["color"] == "accent"
    rt.context.set(EntityRef(ids["T1"], "task", "T1", "PX / T1"))
    await until(lambda: user.find(marker="context-chip").elements.pop().text == "PX / T1")
    save_preferences(context_in_header=False)
    await user.should_not_see(marker="context-chip", retries=60)
    save_preferences(context_in_header=True)
    await user.should_see(marker="context-chip", retries=60)


def width(user: User, marker: str) -> str:
    [element] = user.find(marker=marker).elements
    return element._style["width"]


async def test_columns_resize_and_keep_their_width(user: User, started):
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    assert width(user, "eb-column-0") == "240px"  # the default, from the preferences
    user.find(marker="eb-resize-0").trigger("mousedown", args=300)  # the browser sends the dragged width
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-column-1")
    assert width(user, "eb-column-0") == "300px"  # kept while the column stays open
    assert width(user, "eb-column-1") == "240px"
    user.find(marker="eb-crumb-root").click()
    await user.should_not_see(marker="eb-column-1")
    assert current_preferences().column_width == 240  # resizing does not change the default
    await user.should_not_see(marker="eb-opt-width")  # the default is on the Preferences page only


async def test_clicking_the_current_entity_toggles_the_details_pane(user: User, started):
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-crumb-PX")
    await user.should_see(marker="eb-details")
    user.find(marker="eb-item-PX").click()  # PX is the current entity: hide its details
    await user.should_not_see(marker="eb-details")
    assert not current_preferences().show_details
    await user.should_see(marker="eb-column-1")  # the columns stay as they were
    user.find(marker="eb-item-T1").click()  # another entity: selected, the pane stays hidden
    await user.should_see(marker="eb-crumb-T1")
    await user.should_not_see(marker="eb-details")
    user.find(marker="eb-item-PX").click()  # an ancestor, not the current one: back to it
    await user.should_not_see(marker="eb-crumb-T1")
    await user.should_not_see(marker="eb-details")
    user.find(marker="eb-item-PX").click()  # now current: show the details again
    await user.should_see(marker="eb-details")
    assert current_preferences().show_details


async def test_the_page_opens_on_the_current_context(user: User, started):
    rt, ids = started
    rt.context.set(EntityRef(ids["T2"], "task", "T2", "PX / T2"))
    await user.open(URL)
    await user.should_see(marker="eb-crumb-T2")
    await user.should_see(marker="eb-column-1")
    await user.should_see("PX / T2", marker="eb-fact-path")


async def test_an_unreadable_context_opens_the_roots(user: User, started):
    rt, _ids = started
    rt.context.set(EntityRef("no-such-entity", "task", "GONE", "GONE"))
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    await user.should_not_see(marker="eb-column-1")
    await user.should_not_see(marker="refused")  # no error shown: the roots instead


async def test_the_archived_toggle(user: User, started, org, nc_live):
    _url, ids = nc_live
    from tgzr.orgs.org.auth import system_principal

    res = org.commands.execute(system_principal("test"), "entities.Entity", "archive", {}, ids["T2"])
    wait_projection(org, "entities.tree", res.position)
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")
    user.find(marker="eb-item-PX").click()
    await user.should_see(marker="eb-item-T1")
    await user.should_not_see(marker="eb-item-T2")  # archived: hidden by default
    await user.should_see("Show archived entities")  # the icon's tooltip
    user.find(marker="eb-opt-archived").click()
    await user.should_see(marker="eb-item-T2")
    assert current_preferences().show_archived
    await user.should_see("Hide archived entities")


async def test_invalid_preferences_fall_back_to_the_defaults(user: User, started):
    rt, _ids = started
    rt.apps.documents.write(preferences.key, Stored({"column_width": "wide"}))
    await user.open(f"{URL}/preferences")
    await user.should_see(marker="eb-preferences-invalid")
    assert current_preferences() == Preferences()
    await user.open(URL)
    await user.should_see(marker="eb-item-PX")  # the page still works, with the defaults


async def test_a_viewer_of_one_task_starts_from_it(user: User, nc_live, org, issuer):
    """bob (no role) can read T1 only: no roots; search finds T1, whose project he
    cannot read, so the columns start at T1."""
    url, ids = nc_live
    from tgzr.orgs.org.auth import system_principal

    res = org.commands.execute(
        system_principal("test"),
        "access.Tuple",
        "grant",
        {"object": f"entity:{ids['T1']}", "relation": "viewer", "subject": f"user:{ISSUER}|bob"},
    )
    org.catch_up()
    assert res.position
    rt = start(url, issuer.token(sub="bob"))
    try:
        await user.open(URL)
        await user.should_see(marker="eb-empty-0")
        await user.should_not_see(marker="eb-item-PX")
        user.find(marker="eb-search").type("T").trigger("keydown.enter")
        await user.should_see(marker="eb-result-T1")
        await user.should_not_see(marker="eb-result-T2")
        user.find(marker="eb-result-T1").click()
        await user.should_see(marker="eb-crumb-T1")
        await user.should_see("T1", marker="eb-fact-path")
        await user.should_not_see(marker="eb-item-PX")
    finally:
        stop(rt)


def test_the_entity_tile_is_offered_in_the_row_menu_and_the_details():
    info = app.widgets["entity"]
    ref = EntityRef(id="e1", code="SH010", path="PX / SH010")
    assert info.offered("entity_browser.entity_menu", ref) and info.offered("entity_browser.detail_pane", ref)
    assert not info.offered("processes.entity", ref)  # only the Entity Browser's own places
    assert info.options_of(ref) == {"entity_id": "e1", "label": "", "color": ""}  # its path, read when shown


async def test_the_entity_tile_shows_its_live_path_or_the_user_s_label(user: User, started, org):
    """No label: the path read when shown (a rename shows), its code emphasised; a label: as
    written, whole; an entity that cannot be read says so."""
    from nicegui import ui
    from tgzr.orgs.org.auth import system_principal

    _rt, ids = started
    res = org.commands.execute(system_principal("test"), "entities.Entity", "rename", {"code": "T1b"}, ids["T1"])
    wait_projection(org, "entities.tree", res.position)
    info = app.widgets["entity"]

    @ui.page("/tiles")
    def tiles() -> None:
        with ui.element().mark("tile-live"):
            info.render("widget:entity_browser:entity", entity_id=ids["T1"])
        with ui.element().mark("tile-label"):
            info.render("widget:entity_browser:entity", entity_id=ids["T1"], label="Lookdev / Lighting")
        with ui.element().mark("tile-gone"):
            info.render("widget:entity_browser:entity", entity_id="nope")

    await user.open("/tiles")

    def texts(marker: str) -> list[str]:
        return sorted(e.text for e in user.find(marker=marker).elements)  # elements: a set

    await until(lambda: texts("eb-tile-code") == ["Not available", "T1b"])  # renamed since: the live path
    assert texts("eb-tile-above") == ["", "PX"]
    assert texts("eb-tile-label") == ["Lookdev / Lighting"]  # whole, as written


async def test_an_entity_path_offers_each_code_s_actions(user: User, started):
    """manage.entity_path (client API 3.5): a right click on each code, an arrow after the last;
    codes above ``top`` inert; actions=None: no menu."""
    from nicegui import ui
    from tgzr.edge.nice_client.entity_path import EntityPath
    from tgzr.orgs.contract.builtins import entities as entities_contract

    rt, ids = started
    session = rt.require_session()
    chain = session.q(entities_contract.path, {"id": ids["T1"]})

    @ui.page("/paths")
    def paths() -> None:
        EntityPath(session, chain, on_pick=lambda _e: None, marker="p-all")
        EntityPath(session, chain, on_pick=lambda _e: None, marker="p-top", top=ids["T1"])
        EntityPath(session, chain, on_pick=lambda _e: None, marker="p-none", actions=None)

    await user.open("/paths")
    await user.should_see(marker="p-all-crumb-1")

    def menus_of(marker: str) -> list[ui.element]:
        [crumb] = user.find(marker=marker).elements
        return [c for c in crumb.descendants() if isinstance(c, ui.context_menu)]

    [px_menu] = menus_of("p-all-crumb-0")  # PX, above T1: its own actions
    items = {m for e in px_menu.descendants() for m in e._markers if m.startswith("action-menu-")}
    assert {"action-menu-entity_browser.use_as_context", "action-menu-entity_browser.show_in_browser"} <= items
    [t1_menu] = menus_of("p-all-crumb-1")
    assert t1_menu.descendants()  # T1's
    await user.should_see(marker="p-all-actions")  # the arrow after the last code
    assert menus_of("p-top-crumb-0") == [] and menus_of("p-top-crumb-1") != []  # above top: inert
    assert menus_of("p-none-crumb-0") == [] and menus_of("p-none-crumb-1") == []
    await user.should_not_see(marker="p-none-actions")
    # the arrow's menu: the same actions, run with that level's entity; PX's right-click menu: PX
    from nicegui.testing.user_interaction import UserInteraction

    def run_in(element: ui.element, action: str) -> None:
        [item] = [e for e in element.descendants() if f"action-menu-{action}" in e._markers]
        UserInteraction(user, {item}, None).click()

    [arrow] = user.find(marker="p-all-actions").elements
    run_in(arrow, "entity_browser.use_as_context")
    await until(lambda: rt.context.entity is not None and rt.context.entity.id == ids["T1"])
    assert rt.context.entity.path == "PX / T1"
    run_in(px_menu, "entity_browser.use_as_context")
    await until(lambda: rt.context.entity.id == ids["PX"])


def _system(org, aggregate: str, command: str, payload: dict, aggregate_id: str | None = None, projection: str = ""):
    from tgzr.orgs.org.auth import system_principal

    res = org.commands.execute(system_principal("test"), aggregate, command, payload, aggregate_id)
    wait_projection(org, projection, res.position)


def _tasks_follow_the_basic_scheme(org) -> None:
    payload = {"entity_id": None, "key": "status.scheme", "values": {"by_type": {"task": "basic"}}}
    _system(org, "settings.Value", "set", payload, projection="settings.values")


def _status_shown(user: User) -> str:
    try:
        return user.find(marker="eb-status-text").elements.pop().text
    except AssertionError:
        return ""


def _status_saved(user: User) -> str:
    """The status shown once written (the value asked for shows while it is written)."""
    try:
        user.find(marker="eb-status-pending")
        return ""
    except AssertionError:
        return _status_shown(user)


async def test_the_status_is_edited_in_the_details_pane(user: User, started, org):
    """In place: typed while the type has no status scheme, then chosen from its scheme
    (V3-D75); Escape cancels."""
    rt, ids = started
    await user.open(f"{URL}/?entity={ids['T2']}")
    await user.should_see("PX / T2", marker="eb-fact-path")
    user.find(marker="eb-status-edit").click()
    await user.should_see(marker="eb-status-input")
    user.find(marker="eb-status-input").type("nope").trigger("keydown.escape")
    await user.should_not_see(marker="eb-status-input")
    assert _status_shown(user) == "—"
    user.find(marker="eb-status-edit").click()
    await user.should_see(marker="eb-status-input")
    user.find(marker="eb-status-input").type("blocked").trigger("keydown.enter")
    await until(lambda: _status_saved(user) == "blocked", timeout=10)
    await user.should_not_see(marker="eb-status-color")

    _tasks_follow_the_basic_scheme(org)
    user.find(marker="eb-refresh").click()
    await until(lambda: _status_shown(user) == "blocked (not in the basic scheme)", timeout=10)
    user.find(marker="eb-status-edit").click()
    await user.should_see(marker="eb-status-select", retries=60)
    [choice] = user.find(marker="eb-status-select").elements
    assert list(choice.options) == ["", "todo", "in_progress", "done", "cancel", "blocked"]
    choice.set_value("done")
    await until(lambda: _status_saved(user) == "Done", timeout=10)  # the label
    [dot] = user.find(marker="eb-status-color").elements
    assert dot.text_color == "green"


async def test_icons_take_the_status_color_when_asked(user: User, started, org, default_preferences):
    rt, ids = started
    _tasks_follow_the_basic_scheme(org)
    _system(org, "entities.Entity", "change_status", {"status": "in_progress"}, ids["T1"], "entities.tree")
    await user.open(f"{URL}/?entity={ids['PX']}")
    await user.should_see(marker="eb-icon-T1")
    [icon] = user.find(marker="eb-icon-T1").elements
    assert icon.text_color is None  # off by default
    save_preferences(status_color_icons=True)
    await until(lambda: user.find(marker="eb-icon-T1").elements.pop().text_color == "blue", timeout=10)
    [other] = user.find(marker="eb-icon-T2").elements
    assert other.text_color is None  # no status: the theme's
