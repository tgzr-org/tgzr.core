"""The app as the client loads it, with NiceGUI's user simulation.

The test page stands in for the client's shell: it mounts the app's routes in
``ui.sub_pages`` and renders the header items, the menu and the right panel
above them.
"""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

import pytest
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.example import app as example_app
from tgzr.edge.nice_apps.example.app import Preferences, preferences, state
from tgzr.edge.nice_client.app_manager import NiceAppManager, call
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("example", "tgzr.edge.nice_apps.example:ExamplePlugin", ENTRY_POINT_GROUP)


def test_the_entry_point_is_declared():
    """Only when the package is installed (it is, in the dev workspace)."""
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "example"]
    assert declared == ["tgzr.edge.nice_apps.example:ExamplePlugin"]


def test_the_client_accepts_it():
    report = load_plugins([EP])
    assert report.refused == []
    [loaded] = report.loaded
    assert loaded.app is example_app
    assert list(example_app.pages) == ["/", "/notes", "/notes/{index}", "/widgets", "/preferences", "/context"]
    assert example_app.documents == {"preferences": preferences}
    assert sorted(example_app.widgets) == ["clock", "latest_notes", "note_count"]


@pytest.fixture
async def manager(tmp_path) -> NiceAppManager:
    manager = NiceAppManager(load_plugins([EP]))
    manager.setup(org_url="https://org.test")
    await manager.startup()

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            header.clear()
            menu.clear()
            panel.clear()
            tab.clear()
            with header:  # only the example's: the builtin apps need a running client
                for handler in example_app.header_handlers:
                    await call(handler, app, "/test")
            with menu:
                await manager.render_header_menu(app)
            with panel:
                await manager.render_right_panel(example_app, tab, app, "/test")
            return True

        header = ui.row().mark("header")
        menu = ui.column().mark("menu")
        with ui.tabs():
            tab = ui.tab("example")
        panel = ui.column().mark("right-panel")
        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    return manager


async def test_main_page(user: User, manager):
    await user.open("/apps/example")
    await user.should_see(marker="example-title")
    await user.should_see("Signed in as: no session")
    await user.should_see("0 note(s) in the example app")
    await user.should_see(marker="example-header")
    await user.should_see("New note", marker="example-menu-new")
    await user.should_see("Latest notes")
    await user.should_see("0", marker="example-tab-badge")
    assert state.ready_at is not None and state.connections >= 1


async def test_new_note_from_the_right_panel(user: User, manager):
    await user.open("/apps/example")
    user.find(marker="example-panel-new").click()
    await user.should_see(marker="example-dialog-text")  # the handler is async: the dialog opens a tick later
    user.find(marker="example-dialog-text").type("from the drawer")
    user.find(marker="example-dialog-add").click()
    await user.should_see("1", marker="example-tab-badge")
    await user.open("/apps/example/notes/0")
    await user.should_see("from the drawer", marker="example-note-text")


async def test_notes_pages(user: User, manager):
    await user.open("/apps/example/notes")
    await user.should_see(marker="example-no-notes")
    user.find(marker="example-new-text").type("buy milk")
    user.find(marker="example-add").click()
    await user.should_see(marker="example-note-0")
    await user.should_see("1 note", marker="example-header")
    await user.should_see("1", marker="example-tab-badge")
    await user.open("/apps/example/notes/0")
    await user.should_see("buy milk", marker="example-note-text")
    await user.open("/apps/example/notes/7")
    await user.should_see(marker="example-unknown-note")
    await user.open("/apps/example/notes")
    user.find(marker="example-remove-0").click()
    await user.should_see(marker="example-no-notes")


async def test_widgets_page(user: User, manager):
    await user.open("/apps/example/widgets")
    await user.should_see("widget:example:clock")
    await user.should_see(marker="example-clock")
    await user.should_see(marker="example-latest-notes")
    await user.should_see(marker="example-missing-widget")


async def test_preferences_page_saves_a_user_document_and_reverts_to_the_defaults(user: User, manager):
    assert preferences.load() == Preferences() and not preferences.exists()
    await user.open("/apps/example/preferences")
    await user.should_see("The default preferences.", marker="example-preferences-state")
    assert not user.find(marker="example-preferences-revert").elements.pop().enabled
    # Saving (here through the form's Save button, with the values shown).
    user.find("Save").click()
    await user.should_see("Your own preferences.", marker="example-preferences-state")
    assert preferences.exists() and preferences.load() == Preferences()
    # A change made elsewhere (another page, or another machine through the org) shows up.
    preferences.save(Preferences(panel_notes=2, newest_first=True))
    state.preferences_changes += 1
    await user.should_see("Your own preferences.", marker="example-preferences-state")
    user.find(marker="example-preferences-revert").click()
    await user.should_see("The default preferences.", marker="example-preferences-state")
    assert preferences.load() == Preferences() and not preferences.exists()
    assert manager.documents.keys() == []  # never synced: nothing left behind


async def test_preferences_are_used_by_the_pages(user: User, manager):
    for text in ("one", "two", "three"):
        state.notes.add(text)
    preferences.save(Preferences(panel_notes=2, newest_first=True))
    await user.open("/apps/example/notes")
    await user.should_see(marker="example-note-2")
    panel = user.find(marker="example-latest-notes").elements.pop()
    assert [c.text for c in panel.default_slot.children] == ["• three", "• two"]  # 2 of the 3
    rows = sorted(user.find(kind=ui.row).elements, key=lambda e: e.id)
    marked = [m for r in rows for m in r._markers if m.startswith("example-note-")]
    assert marked == ["example-note-2", "example-note-1", "example-note-0"]  # newest first
    for i in (2, 1, 0):  # leave no note for the other tests
        state.notes.remove(i)


async def test_unusable_preferences_show_why_and_revert_fixes_them(user: User, manager):
    from tgzr.edge.nice_client.user_documents import Stored

    manager.documents.write(preferences.key, Stored({"panel_notes": "many"}))
    await user.open("/apps/example/preferences")
    await user.should_see(marker="example-preferences-invalid")
    user.find(marker="example-preferences-revert").click()
    await user.should_see("The default preferences.", marker="example-preferences-state")


async def test_the_header_counter_follows_the_preferences(user: User, manager):
    assert state.header_counter  # on by default
    await user.open("/apps/example")
    await user.should_see(marker="example-header")
    preferences.save(Preferences(header_counter=False))
    state.preferences_changed()  # what the Preferences page and a sync from the org do
    await user.should_not_see(marker="example-header")
    preferences.delete()
    state.preferences_changed()
    await user.should_see(marker="example-header")


async def test_the_context_page_follows_the_picker_and_runs_python(user: User):
    """Client API 3: ``app.context.entity``, ``@on_context_change``, ``agent.run``, the Host service."""
    from nc_helpers import FakeAgent, client_runtime
    from tgzr.edge.nice_apps.example.app import context_state
    from tgzr.edge.nice_client.context import EntityRef

    agent = FakeAgent()
    rt = client_runtime("https://org.test", "tok", agent=agent, plugins=[example_app], window="none", desktop=True)

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True

        ui.sub_pages(rt.require_apps().routes(enter))

    await user.open("/apps/example/context")
    await user.should_see("No context picked", marker="example-context")
    before = context_state.changes
    rt.context.set(EntityRef("e1", "shot", "SH010", "PX / SH010"))
    await user.should_see("shot PX / SH010", marker="example-context")
    assert context_state.changes == before + 1
    user.find(marker="example-run-python").click()
    await user.should_see("Started (pid 42)", marker="example-run-status")
    [run] = agent.ops("/run")
    assert run["entity_id"] == "e1" and run["profile"] == "python"
    assert agent.ops("/clients/host")[-1]["op"] == "notify"  # the desktop Host
