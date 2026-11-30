"""The client's UI with NiceGUI's user simulation, against a live org: the
shell, the context picker, the deep link, the Manage pages (Environments,
Access, Modules, Plugins, Settings), the signed-out page."""

from __future__ import annotations

import pytest
from nc_helpers import FakeAgent, client_runtime, until
from nc_live import *  # noqa: F403
from nicegui import ui
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.ui import build_ui, prepare
from tgzr.orgs.contract.builtins import access


def context_app() -> tuple[NiceApp, list]:
    """A NiceApp following the context, as the example app's context page does."""
    app = NiceApp("ctxapp", title="Context app")
    seen: list = []

    @app.on_context_change
    def changed(entity: EntityRef | None) -> None:
        seen.append(entity)

    @app.page("/", title="Here")
    def index() -> None:
        entity = app.context.entity
        ui.label(entity.code if entity else "none").mark("ctxapp-entity")

    return app, seen


@pytest.fixture
def started(nc_live, issuer):
    url, ids = nc_live
    app, seen = context_app()
    agent = FakeAgent()
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], agent=agent)
    prepare(rt)
    build_ui(rt)
    yield rt, ids, app, seen, agent
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


async def test_shell_and_launcher(user: User, started):
    await user.open("/")
    await user.should_see(marker="apps-hello")
    await user.should_see(marker="apps-ctxapp")
    await user.should_not_see(marker="context-chip")  # the entity browser's now (not installed here)


async def test_context_picker_sets_the_context_and_apps_follow(user: User, started):
    rt, ids, app, seen, _agent = started
    await user.open("/apps/manage/context")
    await user.should_see(marker="context-pick-PX")
    user.find(marker="context-open-PX").click()
    await user.should_see(marker="context-pick-T1")
    user.find(marker="context-pick-T1").click()
    await user.should_see("Current: PX / T1", marker="context-current")
    assert rt.context.entity is not None and rt.context.entity.id == ids["T1"]
    await until(lambda: seen and seen[-1].code == "T1")
    await user.open("/apps/ctxapp")
    await user.should_see("T1", marker="ctxapp-entity")


async def test_context_search(user: User, started):
    rt, ids, *_ = started
    await user.open("/apps/manage/context")
    await user.should_see(marker="context-search")  # the page is built once the client is connected
    user.find(marker="context-search").type("T2").trigger("keydown.enter")
    await user.should_see(marker="context-result-T2")
    user.find(marker="context-result-T2").click()
    await user.should_see("Current: PX / T2", marker="context-current")


BLENDER = "action-manage.open_in_blender"  # an action on the Context page (V3-D58)


async def test_open_in_blender_runs_the_dcc_in_the_current_context(user: User, started):
    rt, ids, _app, _seen, agent = started
    rt.context.set(EntityRef(ids["T2"], "task", "T2", "PX / T2"))
    await user.open("/apps/manage/context")
    await user.should_see(marker=BLENDER)
    user.find(marker=BLENDER).click()
    await user.should_see("Starting in PX / T2")
    [run] = agent.ops("/run")
    assert run["entity_id"] == ids["T2"] and run["profile"] == "dcc:blender" and run["dcc"] == "blender"
    assert run["argv"] == []


async def test_open_in_blender_says_why_it_cannot_start(user: User, started):
    """Without a context the action is not offered (its item is the context); it appears when
    one is picked, and the agent's refusal is told."""
    rt, ids, _app, _seen, agent = started
    agent.extra["/run"] = lambda _b: (409, {"error": "T2 needs Blender ~=5.3.0; installed: 5.2.1"})
    await user.open("/apps/manage/context")
    await user.should_see(marker="context-current")
    await user.should_not_see(marker=BLENDER)
    rt.context.set(EntityRef(ids["T2"], "task", "T2", "PX / T2"))
    await user.should_see(marker=BLENDER, retries=60)
    user.find(marker=BLENDER).click()
    await user.should_see("Open in Blender: T2 needs Blender ~=5.3.0; installed: 5.2.1")


async def test_deep_link_selects_the_context_and_runs_the_dcc(user: User, started):
    rt, ids, _app, _seen, agent = started
    await user.open(f"/_tgzr/context/{ids['T2']}?run=blender")
    await user.should_see(marker="apps-hello")
    assert rt.context.entity is not None and rt.context.entity.code == "T2"
    [run] = agent.ops("/run")
    assert run["entity_id"] == ids["T2"] and run["profile"] == "dcc:blender" and run["dcc"] == "blender"


async def test_environments_page(user: User, started):
    rt, ids, *_ = started
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))
    await user.open("/apps/manage/environments")
    await user.should_see("Context: PX", marker="env-context")
    await user.should_see(marker="env-no-spec")
    await user.should_see(marker="env-lock")
    await user.should_see(marker="env-explain")
    await user.should_see(marker="env-store")  # the agent's environments
    user.find(marker="env-refresh").click()
    await user.should_see("Refresh asked")


async def test_access_page_lists_grants_and_revokes(user: User, started):
    rt, ids, *_ = started
    s = rt.require_session()
    bob = f"user:{ISSUER}|bob"
    s.c(access.grant, {"object": f"entity:{ids['PX']}", "relation": "editor", "subject": bob})
    rt.context.set(EntityRef(ids["PX"], "project", "PX", "PX"))

    def holders():
        return [(h.subject, h.relation) for h in s.q(access.who, {"object": f"entity:{ids['PX']}"})]

    await until(lambda: (bob, "editor") in holders())
    await user.open("/apps/manage/access")
    await user.should_see(f"entity:{ids['PX']}", marker="access-object")
    await user.should_see(marker=f"holder-{bob}")
    user.find(marker=f"revoke-{bob}-editor").click()
    await until(lambda: (bob, "editor") not in holders())


async def test_modules_and_run_a_query(user: User, started):
    await user.open("/apps/manage/modules/entities")
    await user.should_see(marker="module-title")
    await user.should_see(marker="run-query-entities.search")
    await user.open("/apps/manage/modules/entities/run/query/entities.search")
    await user.should_see(marker="run-form")
    user.find("Text").type("PX")
    user.find("Run").click()
    await user.should_see(marker="run-json")


async def test_plugins_overview_and_settings(user: User, started):
    await user.open("/apps/manage/plugins")
    await user.should_see(marker="plugins-loaded")
    await user.should_see(marker="services")
    await user.open("/apps/manage")
    await user.should_see(marker="client-api")
    await user.open("/apps/manage/settings")
    await user.should_see(marker="settings-form")


async def test_signed_out_page_signs_in_through_the_agent(user: User, nc_live):
    url, _ids = nc_live
    agent = FakeAgent(token=None)  # the broker has no session for this org
    from tgzr.edge.agent.client import BrokerTokenSource
    from tgzr.edge.nice_client.session import ClientSession

    rt = client_runtime(url, None, agent=agent)
    rt.session = ClientSession(url, BrokerTokenSource(agent.client(), url), agent=rt.agent, timeout=10)
    prepare(rt)
    build_ui(rt)
    await user.open("/")
    await user.should_see(marker="signed-out")
    user.find(marker="sign-in").click()
    await until(lambda: agent.ops("/signin") == [{"org": url}])


def test_a_route_added_after_the_catch_all_page_is_reached(tmp_path):
    """An app's ``add_static_file`` while a page draws: the file, not the shell page."""
    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse
    from fastapi.testclient import TestClient
    from tgzr.edge.nice_client.ui import CATCH_ALL, keep_catch_all_last

    app = FastAPI()
    keep_catch_all_last(app.router)
    app.get("/")(lambda: PlainTextResponse("shell"))
    app.get(CATCH_ALL)(lambda: PlainTextResponse("shell"))
    app.get("/_nicegui/auto/static/x/icon.svg")(lambda: PlainTextResponse("icon"))  # added later
    app.router.routes.insert(len(app.router.routes), app.router.routes[0])  # an insert at the end too
    client = TestClient(app)
    assert client.get("/_nicegui/auto/static/x/icon.svg").text == "icon"
    assert client.get("/apps/hub").text == "shell"
    assert getattr(app.router.routes[-1], "path", None) == CATCH_ALL


def test_build_ui_keeps_the_catch_all_page_last(started):
    from nicegui import core
    from tgzr.edge.nice_client.ui import CATCH_ALL

    served = core.app.add_static_file(local_file=__file__)  # after build_ui, like the hub
    assert getattr(core.app.router.routes[-1], "path", None) == CATCH_ALL
    paths = [getattr(r, "path", None) for r in core.app.router.routes]
    assert paths.index(served) < paths.index(CATCH_ALL)


async def test_drawers_are_resizable_and_the_header_wraps(user: User, started):
    rt, _ids, app, _seen, _agent = started

    @app.header
    def many(_app, _path) -> None:  # an app with many header items
        for i in range(12):
            ui.button(f"item {i}").mark(f"many-{i}")

    await user.open("/apps/ctxapp")
    await user.should_see(marker="ctxapp-entity")
    [header] = user.find(marker="app-header").elements
    assert "flex-wrap" in header.classes and "overflow-x-auto" not in header.classes
    [left] = user.find(marker="shell-left").elements
    [right] = user.find(marker="shell-right").elements
    assert (left.props["width"], right.props["width"]) == (220, 300)
    user.find(marker="resize-left_drawer").trigger("mousedown", args=260)  # the dragged width
    user.find(marker="resize-right_drawer").trigger("mousedown", args=5000)
    assert (left.props["width"], right.props["width"]) == (260, 640)  # clamped


async def test_presenting_hides_the_shell_without_changing_the_panel_states(user: User, started):
    rt, _ids, app, _seen, _agent = started

    @app.page("/present")
    def present() -> None:
        ui.button("Present", on_click=lambda: app.context.set_presenting(True)).mark("present-on")
        ui.button("Stop", on_click=lambda: app.context.set_presenting(False)).mark("present-off")

    await user.open("/apps/ctxapp/present")
    await user.should_see(marker="present-on")
    [header] = user.find(marker="shell-header").elements
    [left] = user.find(marker="shell-left").elements
    toggles = [user.find(marker=f"toggle-{name}").elements.pop() for name in ("header", "left_drawer", "right_drawer")]
    state = rt.require_apps().shell.panels(app)
    before = (state.header, state.left_drawer, state.right_drawer)
    assert header.value and left.value

    user.find(marker="present-on").click()
    assert not header.value and not left.value
    assert not any(t.visible for t in toggles)
    assert (state.header, state.left_drawer, state.right_drawer) == before  # not remembered

    user.find(marker="present-off").click()
    assert header.value and left.value
    assert all(t.visible for t in toggles)


async def test_packages_page_offers_restart_once_the_new_environment_is_ready(user: User, started):
    rt, _ids, _app, _seen, agent = started
    rt.lock_hash = "L1"
    agent.extra["/clients/overlay"] = lambda body: (200, {"lock_hash": "L2"})
    row: dict = {"org": rt.org_url, "pending": None, "ui_failed": {}, "ui_org_lock": "L0", "ui_target": "L2"}
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    await user.open("/apps/manage/packages")
    await user.should_see(marker="packages-save")
    await user.should_not_see(marker="packages-restart")
    user.find(marker="packages-text").type("acme.notes")
    user.find(marker="packages-save").click()
    await user.should_see("Installing your packages", marker="packages-next")
    await user.should_not_see(marker="packages-restart")  # not built yet: a restart would start the old one
    row["pending"] = "L2"
    await user.should_see(marker="packages-restart", retries=30)  # the page follows the agent
    await user.should_see("Ready: restart to use them.")


async def test_the_attention_page_explains_the_badge(user: User, started):
    """Manage > Attention: the badge's number and each module's part (org.attention)."""
    await user.open("/apps/manage/attention")
    await user.should_see(marker="attention-total", retries=60)
    assert user.find(marker="attention-total").elements.pop().text == "0"
    await user.should_see(marker="attention-row-tasks")  # the tasks module counts open tasks assigned to you
    assert user.find(marker="attention-count-tasks").elements.pop().text == "0"
    user.find(marker="attention-refresh").click()
    await user.should_see(marker="attention-row-tasks", retries=60)
