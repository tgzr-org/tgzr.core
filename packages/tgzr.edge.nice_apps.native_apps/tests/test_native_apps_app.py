"""Native Apps in the client (NiceGUI's user simulation): the plugins and their executables,
running in the context, the environments page, the service and the plugins' actions."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

import pytest
from na_fakes import FakeRunner, FakeSession, Pyapp, Viewer
from na_wheels import make_project
from nc_helpers import entity_menu_elsewhere
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.native_apps import app as native_app
from tgzr.edge.nice_apps.native_apps import core
from tgzr.edge.nice_apps.native_apps.actions import actions_for
from tgzr.edge.nice_apps.native_apps.services import NativeAppsService
from tgzr.edge.nice_client.actions import run_action
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins
from tgzr.libs.native_apps import AmbiguousApp, Manifest, NativeApps, Use

EP = EntryPoint("native_apps", "tgzr.edge.nice_apps.native_apps:NativeAppsPlugin", ENTRY_POINT_GROUP)
EB = EntryPoint("entity_browser", "tgzr.edge.nice_apps.entity_browser:EntityBrowserPlugin", ENTRY_POINT_GROUP)
ORG = "https://org.test"
SH010 = EntityRef("SH010", "shot", "SH010", "PX / SH010")


def test_the_entry_points_are_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "native_apps"]
    assert declared == ["tgzr.edge.nice_apps.native_apps:NativeAppsPlugin"]
    actions = [ep.value for ep in entry_points(group="tgzr.edge.actions") if ep.name == "native_app_blender"]
    assert actions == ["tgzr.edge.native_apps.blender.actions:package"]
    assert list(native_app.pages) == ["/", "/environments"]


@pytest.fixture
async def started(tmp_path):
    core.reset()
    manager = NiceAppManager(load_plugins([EP, EB]), action_packages=[actions_for(Pyapp)])
    manager.setup(org_url=ORG)
    assert manager.report.refused == []
    await manager.startup()
    levels = {"SH010": [("PX", "PX", {"apps": {"viewer": {"version": None}}, "extensions": {}})]}
    runner = FakeRunner()
    apps = NativeApps(
        ORG,
        tmp_path / "native_apps",
        session=FakeSession(
            levels,
            paths={
                "SH010": [
                    {"id": "PX", "type": "project", "code": "PX", "name": "Project X"},
                    {"id": "SH010", "type": "shot", "code": "SH010", "name": ""},
                ]
            },
            type_icons={"shot": "movie"},
        ),
        runner=runner,
        plugins=[Pyapp(), Viewer()],
        indexes=[],
    )
    apps.environments.ensure = lambda *a, **k: None  # type: ignore[method-assign]  # no uv here
    core.install(native_app.context, apps)

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(_app) -> bool:
            return True

        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    yield manager, apps, runner
    core.reset()


async def test_the_page_lists_plugins_and_saves_executables(user: User, started, tmp_path):
    _manager, apps, _runner = started
    await user.open("/apps/native_apps")
    await user.should_see(marker="na-app-pyapp")
    await user.should_see(marker="na-app-viewer")
    await user.should_see("Pick an entity in the header to run an app in its context.")
    exe = tmp_path / "viewer.bin"
    user.find(marker="na-exe-viewer-any").type(str(exe))
    user.find(marker="na-save-viewer-any").click()
    assert apps.config.load().app("viewer").executable == str(exe)
    user.find(marker="na-exe-pyapp-1.0").type("/opt/py1")
    user.find(marker="na-save-pyapp-1.0").click()
    assert apps.config.load().app("pyapp").executables == {"1.0": "/opt/py1"}
    user.find(marker="na-search-pyapp").click()
    await user.should_see(marker="na-found-pyapp-2.0")


async def test_run_in_the_context_and_say_what_is_missing(user: User, started, tmp_path):
    _manager, apps, runner = started
    native_app.context.set_entity(SH010)
    await user.open("/apps/native_apps")
    await user.should_see("Settings of shot PX / SH010.")
    user.find(marker="na-run-viewer").click()
    await user.should_see("cannot run Viewer: not configured; set its executable in Native Apps > Viewer")
    exe = tmp_path / "viewer.bin"
    exe.write_text("")
    apps.config.set_executable("viewer", None, str(exe))
    user.find(marker="na-run-viewer").click()
    await user.should_see("Viewer started in PX / SH010")
    assert runner.bodies[-1]["argv"] == [str(exe)] and runner.bodies[-1]["entity_id"] == "SH010"


async def test_the_service_opens_a_file_and_refuses_ambiguity_without_a_window(started, tmp_path):
    manager, apps, runner = started
    exe = tmp_path / "viewer.bin"
    exe.write_text("")
    apps.config.set_executable("viewer", None, str(exe))
    impl = manager.service(NativeAppsService)  # Native Apps' own implementation
    assert [a.name for a in impl.apps()] == ["pyapp", "viewer"]
    assert impl.apps_for("/x/a.png") == ["viewer"]
    record = await impl.open("/x/a.png", SH010)
    assert record["argv"] == [str(exe), "/x/a.png"]
    await impl.run("viewer", SH010, ["/x/b.png"], env={"STUDIO_REQUEST": '{"shot": "SH010"}'})
    env = {op["name"]: op.get("value") for op in runner.bodies[-1]["env_ops"]}
    assert env["STUDIO_REQUEST"] == '{"shot": "SH010"}'
    await impl.open("/x/c.png", SH010, env={"STUDIO_REQUEST": "open"})
    assert {op["name"]: op.get("value") for op in runner.bodies[-1]["env_ops"]}["STUDIO_REQUEST"] == "open"
    native_app.context.runtime.window = "headless"
    try:
        with pytest.raises(AmbiguousApp):
            await impl.open("/x/a.py", SH010)
    finally:
        native_app.context.runtime.window = "browser"


async def test_a_plugin_action_runs_its_app_in_the_entity(started, tmp_path):
    manager, apps, runner = started
    result = await run_action(manager, "native_app_pyapp.open_pyapp", context="manage.context", item=SH010)
    assert result is not None and result.message == "PyApp started in PX / SH010"
    assert runner.bodies[-1]["label"]["app"] == "PyApp" and runner.bodies[-1]["entity_id"] == "SH010"


async def test_open_lists_the_apps_and_starts_the_selected_one(user: User, started):
    import asyncio

    manager, apps, runner = started
    await user.open("/apps/native_apps")

    async def go():
        with user.client.content:  # the page's slot: the dialog opens there
            return await run_action(manager, "native_apps.open", context="manage.context", item=SH010)

    task = asyncio.create_task(go())
    await user.should_see(marker="na-open-pyapp")
    await user.should_see(marker="na-open-viewer")
    user.find(marker="na-open-viewer").click()
    user.find(marker="na-open-pyapp").click()  # the selection follows the last click
    user.find(marker="na-open-ok").click()
    result = await task
    assert result is not None and result.message == "PyApp started in PX / SH010"
    assert runner.bodies[-1]["entity_id"] == "SH010"


async def test_the_environments_page(user: User, started):
    _manager, apps, _runner = started
    await user.open("/apps/native_apps/environments")
    await user.should_see(marker="na-envs-none")


async def test_editable_packages_are_set_on_this_computer_and_said_at_each_run(user: User, started, tmp_path):
    manager, apps, runner = started
    native_app.context.set_entity(SH010)
    await user.open("/apps/native_apps")
    await user.should_see(marker="na-editable-input-pyapp")
    await user.should_not_see(marker="na-editable-input-viewer")  # no Python: no editable packages
    [advanced] = user.find(marker="na-advanced-pyapp").elements
    assert advanced.value is False  # under Advanced, closed while none is set
    user.find(marker="na-editable-input-pyapp").type(str(tmp_path / "nope"))
    user.find(marker="na-editable-add-pyapp").click()
    await user.should_see("does not exist")
    assert apps.config.load().app("pyapp").editable == []
    tool = make_project(tmp_path / "dev" / "acme-tool", "acme-tool")
    user.find(marker="na-editable-input-pyapp").clear().type(str(tool))
    user.find(marker="na-editable-add-pyapp").click()
    await user.should_see(marker="na-editable-pyapp-acme-tool")
    assert apps.config.load().app("pyapp").editable == [str(tool)]

    await user.open("/apps/native_apps")  # obvious on the app's card
    await user.should_see(marker="na-editable-badge-pyapp")
    [advanced] = user.find(marker="na-advanced-pyapp").elements
    assert advanced.value is True  # open: some are set
    user.find(marker="na-run-pyapp").click()
    await user.should_see("PyApp started in PX / SH010 with editable packages: acme-tool (this computer only)")
    assert runner.bodies[-1]["label"]["editable"] == "acme-tool"
    result = await run_action(manager, "native_app_pyapp.open_pyapp", context="manage.context", item=SH010)
    assert result is not None and result.message_type == "info"
    assert result.message == "PyApp started in PX / SH010 with editable packages: acme-tool (this computer only)"

    user.find(marker="na-editable-remove-pyapp").click()
    await user.should_not_see(marker="na-editable-pyapp-acme-tool")
    assert apps.config.load().app("pyapp").editable == []


async def test_the_environments_page_shows_editable_packages(user: User, started, tmp_path):
    _manager, apps, _runner = started
    env = apps.environments.folder / "k1"
    env.mkdir(parents=True)
    manifest = Manifest(
        key="k1",
        requirements=[],
        python_version="3.13",
        python_platform="x86_64-unknown-linux-gnu",
        indexes=[],
        editable={"acme-tool": "/home/dev/acme-tool"},
    )
    (env / "manifest.json").write_text(manifest.model_dump_json())
    await user.open("/apps/native_apps/environments")
    await user.should_see(marker="na-env-editable-k1")
    await user.should_see("Editable: acme-tool from /home/dev/acme-tool (this computer only)")


def _tooltip(user: User, marker: str) -> str:
    """The text of the tooltip ``.tooltip()`` added to the element (a sibling targeting it)."""
    [element] = user.find(marker=marker).elements
    parent = element.parent_slot.parent  # type: ignore[union-attr]
    target = f"#{element.html_id}"
    return next(e.text for e in parent.descendants() if isinstance(e, ui.tooltip) and e.props.get("target") == target)


async def test_environment_users_show_their_path_and_the_entity_browser_s_action(user: User, started):
    manager, apps, _runner = started
    env = apps.environments.folder / "k2"
    env.mkdir(parents=True)
    manifest = Manifest(
        key="k2",
        requirements=["acme"],
        python_version="3.13",
        python_platform="x86_64-unknown-linux-gnu",
        indexes=[],
        users=[Use(entity_id="SH010", app="pyapp"), Use(entity_id="GONE", app="blender")],
    )
    (env / "manifest.json").write_text(manifest.model_dump_json())
    await user.open("/apps/native_apps/environments")
    # A dropdown: the type's icon and the path; the actions inside.
    await user.should_see("PX / SH010", marker="na-env-user-SH010")
    await user.should_see("PyApp in")
    [button] = user.find(marker="na-env-user-SH010").elements
    assert button.props["icon"] == "movie" and button.props.get("color") != "warning"
    assert _tooltip(user, "na-env-user-SH010") == "code SH010 · type shot · id SH010"
    await user.should_see(marker="action-menu-entity_browser.show_in_browser")
    await user.should_see("Make current", marker="action-menu-entity_browser.use_as_context")
    # Not readable: the same button, in the warning color, its menu saying so.
    [gone] = user.find(marker="na-env-user-GONE").elements
    assert gone.text == "GONE" and gone.props["color"] == "warning"
    await user.should_see(
        "GONE cannot be found: it was removed, or you may not read it", marker="na-env-user-gone-GONE"
    )

    shot = EntityRef("SH010", "shot", "SH010", "PX / SH010")
    result = await run_action(
        manager, "entity_browser.show_in_browser", context="native_apps.environment_user", item=shot
    )
    assert result is not None and result.navigate_to == "/apps/entity_browser/?entity=SH010"
    assert native_app.context.entity is None  # the context does not change


def test_a_native_app_opens_from_the_entity_menu_of_any_app():
    package = actions_for(Pyapp)
    assert {f"{package.name}.{a.id}" for a in package.actions} <= entity_menu_elsewhere(action_packages=[package])
