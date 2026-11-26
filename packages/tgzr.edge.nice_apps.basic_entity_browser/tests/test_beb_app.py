"""The Entity Browser in the client's shell, with NiceGUI's user simulation,
against a live org seeded with project PX and its tasks T1 and T2."""

from __future__ import annotations

from importlib.metadata import entry_points

import pytest
from nc_helpers import FakeAgent, client_runtime, until, wait_projection
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_apps.basic_entity_browser import BasicEntityBrowserPlugin
from tgzr.edge.nice_apps.basic_entity_browser.app import app, current_settings, save_settings, settings
from tgzr.edge.nice_apps.basic_entity_browser.model import Settings
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.edge.nice_client.user_documents import Stored

URL = "/apps/basic_entity_browser"


def test_the_entry_point_is_declared():
    [ep] = [e for e in entry_points(group=ENTRY_POINT_GROUP) if e.name == "basic_entity_browser"]
    assert ep.load() is BasicEntityBrowserPlugin
    assert BasicEntityBrowserPlugin().get_app() is app
    assert list(app.pages) == ["/", "/settings"] and app.documents == {"settings": settings}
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
    await user.should_see(marker="beb-item-PX")
    user.find(marker="beb-item-PX").click()
    await user.should_see(marker="beb-item-T1")  # PX's tasks in a second column
    await user.should_see(marker="beb-column-1")
    await user.should_see(marker="beb-crumb-PX")
    await user.should_see("Project", marker="beb-fact-type")
    user.find(marker="beb-item-T1").click()
    await user.should_see(marker="beb-crumb-T1")
    await user.should_see("PX / T1", marker="beb-fact-path")
    await user.should_see("48", marker="beb-attr-frames")
    await user.should_not_see(marker="beb-column-2")  # a task cannot have children: no column

    user.find(marker="beb-use-context").click()
    await until(lambda: rt.context.entity is not None and rt.context.entity.id == ids["T1"])
    assert rt.context.entity.path == "PX / T1"

    user.find(marker="beb-crumb-root").click()  # back to the roots: nothing selected
    await user.should_not_see(marker="beb-crumb-PX")
    await user.should_not_see(marker="beb-column-1")
    await user.should_see("Select an entity", marker="beb-details")
    [pane] = user.find(marker="beb-details").elements
    assert "tgzr-drawer" in pane.classes  # styled by the theme like the drawers


@pytest.fixture
def default_settings():
    """The test changes the saved settings: back to the defaults after it."""
    yield
    save_settings(**Settings().model_dump())


def search_for(user: User, text: str) -> None:
    user.find(marker="beb-search").clear().type(text).trigger("keydown.enter")


async def test_search_opens_the_columns_down_to_the_result(user: User, started, default_settings):
    await user.open(URL)
    await user.should_see(marker="beb-search")
    search_for(user, "T2")
    await user.should_see("PX / T2", marker="beb-result-T2")
    user.find(marker="beb-result-T2").click()
    await user.should_see(marker="beb-crumb-T2")
    await user.should_see(marker="beb-column-1")
    await user.should_see("PX / T2", marker="beb-fact-path")
    await user.should_see(marker="beb-result-T2")  # the results stay
    user.find(marker="beb-result-T2").click()  # the selected entity again: the details pane hides
    await user.should_not_see(marker="beb-details")
    await user.should_see(marker="beb-result-T2")
    user.find(marker="beb-search").trigger("keydown.escape")
    await user.should_not_see(marker="beb-results")


async def test_search_under_the_selected_entity(user: User, started, default_settings):
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")
    user.find(marker="beb-item-PX").click()
    await user.should_see(marker="beb-crumb-PX")
    user.find(marker="beb-opt-search-under").click()
    await until(lambda: current_settings().search_under_selected)
    search_for(user, "X")
    await user.should_see("Nothing found", marker="beb-search-count")  # not PX itself
    await user.should_see("under PX", marker="beb-search-scope")
    search_for(user, "T")
    await user.should_see(marker="beb-result-T1")
    await user.should_see(marker="beb-result-T2")
    await user.should_not_see(marker="beb-result-PX")
    user.find(marker="beb-opt-search-under").click()  # everywhere: searches again
    await user.should_not_see(marker="beb-search-scope")
    user.find(marker="beb-results-close").click()
    await user.should_not_see(marker="beb-results")


async def test_search_by_type(user: User, started):
    await user.open(URL)
    await user.should_see(marker="beb-search")
    search_for(user, "X")
    await user.should_see(marker="beb-result-PX")
    user.find(marker="beb-search-type-task").click()  # searches again
    await user.should_see("Nothing found", marker="beb-search-count")
    await user.should_see("Task", marker="beb-search-scope")
    user.find(marker="beb-search-type-any").click()
    await user.should_see(marker="beb-result-PX")


def enabled(user: User, marker: str) -> bool:
    [element] = user.find(marker=marker).elements
    return element.enabled


async def test_search_results_by_pages(user: User, started, default_settings):
    save_settings(search_limit=1)
    await user.open(URL)
    await user.should_see(marker="beb-search")
    search_for(user, "T")
    await user.should_see(marker="beb-result-T1")
    assert not enabled(user, "beb-results-prev") and enabled(user, "beb-results-next")
    user.find(marker="beb-results-next").click()
    await user.should_see(marker="beb-result-T2")
    await user.should_not_see(marker="beb-result-T1")
    await user.should_see("2–2", marker="beb-search-count")
    assert enabled(user, "beb-results-prev") and not enabled(user, "beb-results-next")
    user.find(marker="beb-results-prev").click()
    await user.should_see(marker="beb-result-T1")


async def test_top_bar_options_are_the_saved_settings(user: User, started):
    await user.open(URL)
    await user.should_see(marker="beb-details")
    user.find(marker="beb-opt-details").click()
    await user.should_not_see(marker="beb-details")
    await until(lambda: settings.exists() and not current_settings().show_details)
    await user.open(f"{URL}/settings")
    await user.should_see("Your own settings.", marker="beb-settings-state")
    user.find(marker="beb-settings-revert").click()
    await user.should_see("The default settings.", marker="beb-settings-state")
    assert current_settings() == Settings()


def width(user: User, marker: str) -> str:
    [element] = user.find(marker=marker).elements
    return element._style["width"]


async def test_columns_resize_and_keep_their_width(user: User, started):
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")
    assert width(user, "beb-column-0") == "240px"  # the default, from the settings
    user.find(marker="beb-resize-0").trigger("mousedown", args=300)  # the browser sends the dragged width
    user.find(marker="beb-item-PX").click()
    await user.should_see(marker="beb-column-1")
    assert width(user, "beb-column-0") == "300px"  # kept while the column stays open
    assert width(user, "beb-column-1") == "240px"
    user.find(marker="beb-crumb-root").click()
    await user.should_not_see(marker="beb-column-1")
    assert current_settings().column_width == 240  # resizing does not change the default
    await user.should_not_see(marker="beb-opt-width")  # the default is on the Settings page only


async def test_clicking_the_current_entity_toggles_the_details_pane(user: User, started):
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")
    user.find(marker="beb-item-PX").click()
    await user.should_see(marker="beb-crumb-PX")
    await user.should_see(marker="beb-details")
    user.find(marker="beb-item-PX").click()  # PX is the current entity: hide its details
    await user.should_not_see(marker="beb-details")
    assert not current_settings().show_details
    await user.should_see(marker="beb-column-1")  # the columns stay as they were
    user.find(marker="beb-item-T1").click()  # another entity: selected, the pane stays hidden
    await user.should_see(marker="beb-crumb-T1")
    await user.should_not_see(marker="beb-details")
    user.find(marker="beb-item-PX").click()  # an ancestor, not the current one: back to it
    await user.should_not_see(marker="beb-crumb-T1")
    await user.should_not_see(marker="beb-details")
    user.find(marker="beb-item-PX").click()  # now current: show the details again
    await user.should_see(marker="beb-details")
    assert current_settings().show_details


async def test_the_page_opens_on_the_current_context(user: User, started):
    rt, ids = started
    rt.context.set(EntityRef(ids["T2"], "task", "T2", "PX / T2"))
    await user.open(URL)
    await user.should_see(marker="beb-crumb-T2")
    await user.should_see(marker="beb-column-1")
    await user.should_see("PX / T2", marker="beb-fact-path")


async def test_an_unreadable_context_opens_the_roots(user: User, started):
    rt, _ids = started
    rt.context.set(EntityRef("no-such-entity", "task", "GONE", "GONE"))
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")
    await user.should_not_see(marker="beb-column-1")
    await user.should_not_see(marker="refused")  # no error shown: the roots instead


async def test_the_archived_toggle(user: User, started, org, nc_live):
    _url, ids = nc_live
    from tgzr.orgs.org.auth import system_principal

    res = org.commands.execute(system_principal("test"), "entities.Entity", "archive", {}, ids["T2"])
    wait_projection(org, "entities.tree", res.position)
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")
    user.find(marker="beb-item-PX").click()
    await user.should_see(marker="beb-item-T1")
    await user.should_not_see(marker="beb-item-T2")  # archived: hidden by default
    await user.should_see("Show archived entities")  # the icon's tooltip
    user.find(marker="beb-opt-archived").click()
    await user.should_see(marker="beb-item-T2")
    assert current_settings().show_archived
    await user.should_see("Hide archived entities")


async def test_invalid_settings_fall_back_to_the_defaults(user: User, started):
    rt, _ids = started
    rt.apps.documents.write(settings.key, Stored({"column_width": "wide"}))
    await user.open(f"{URL}/settings")
    await user.should_see(marker="beb-settings-invalid")
    assert current_settings() == Settings()
    await user.open(URL)
    await user.should_see(marker="beb-item-PX")  # the page still works, with the defaults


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
        await user.should_see(marker="beb-empty-0")
        await user.should_not_see(marker="beb-item-PX")
        user.find(marker="beb-search").type("T").trigger("keydown.enter")
        await user.should_see(marker="beb-result-T1")
        await user.should_not_see(marker="beb-result-T2")
        user.find(marker="beb-result-T1").click()
        await user.should_see(marker="beb-crumb-T1")
        await user.should_see("T1", marker="beb-fact-path")
        await user.should_not_see(marker="beb-item-PX")
    finally:
        stop(rt)
