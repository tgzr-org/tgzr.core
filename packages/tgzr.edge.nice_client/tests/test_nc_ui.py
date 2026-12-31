"""The client's UI with NiceGUI's user simulation, against a live org: the
shell, the context picker, the deep link, the Manage pages (Environments,
Access, Modules, Plugins, Preferences), the signed-out page."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from nc_helpers import FakeAgent, client_runtime, until
from nc_live import *  # noqa: F403
from nicegui import ui
from nicegui.testing import User
from org_conftest import ISSUER
from tgzr.edge.nice_client.address import push_address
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


async def test_deep_link_selects_the_context(user: User, started):
    rt, ids, *_ = started
    await user.open(f"/_tgzr/context/{ids['T2']}")
    await user.should_see(marker="apps-hello")
    assert rt.context.entity is not None and rt.context.entity.code == "T2"


async def test_environments_page(user: User, started):
    rt, ids, *_ = started
    await user.open("/apps/manage/environments")
    await user.should_see(marker="env-store")  # the agent's environments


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


async def test_plugins_overview_and_preferences(user: User, started):
    await user.open("/apps/manage/plugins")
    await user.should_see(marker="plugins-loaded")
    await user.should_see(marker="services")
    rt = started[0]
    rt.dev_repo, rt.lock_hash = "/work/tgzr.core", "dev"
    await user.open("/apps/manage")
    await user.should_see(marker="client-api")
    await user.should_see("Home: none", marker="home-dir")  # tests: no home
    await user.should_see("Dev repo: /work/tgzr.core", marker="home-dev-repo")
    await user.should_see("tgzr 9.1 (Qt window)", marker="home-tgzr")
    await user.should_see("Agent 9.1 (Python 3.12.3)", marker="home-agent")
    await user.should_see("tgzr.edge.home_manager 9.1")
    await user.should_see("UI environment: the dev repo's", marker="home-ui-env")
    await user.should_see(marker="home-client")
    await user.open("/apps/manage/preferences")
    await user.should_see(marker="preferences-form")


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


async def test_the_signed_out_page_cancels_a_sign_in_that_never_comes_back(user: User, nc_live):
    """A provider that refuses the redirect URI never sends the browser back: Cancel stops
    the wait, and a cancelled attempt's answer is not shown as a failure."""
    url, _ids = nc_live
    agent = FakeAgent(token=None)
    released = threading.Event()

    def waiting(_body):
        released.wait(10)
        return 409, {"error": "sign-in cancelled", "cancelled": True}

    def cancel(_body):
        released.set()
        return 200, {"org": url, "cancelled": True}

    agent.extra["/signin"] = waiting
    agent.extra["/signin/cancel"] = cancel
    from tgzr.edge.agent.client import BrokerTokenSource
    from tgzr.edge.nice_client.session import ClientSession

    rt = client_runtime(url, None, agent=agent)
    rt.session = ClientSession(url, BrokerTokenSource(agent.client(), url), agent=rt.agent, timeout=10)
    prepare(rt)
    build_ui(rt)
    await user.open("/")
    await user.should_see(marker="signed-out")
    await user.should_not_see(marker="sign-in-cancel")
    user.find(marker="sign-in").click()
    await user.should_see("Waiting for the sign-in in your browser...", marker="retry-error")
    user.find(marker="sign-in-cancel").click()
    await user.should_see("Sign-in cancelled.", marker="retry-error")
    await until(lambda: agent.ops("/signin/cancel") == [{"org": url}])
    await asyncio.sleep(0.3)  # the cancelled /signin answered meanwhile: its failure is not shown
    await user.should_see("Sign-in cancelled.", marker="retry-error")
    await user.should_not_see(marker="sign-in-cancel")


def _old_info(url: str, client_api: str | None = "3.2") -> dict:
    return {"organization": "Old Org", "version": "0.333", "client_api": client_api}


@pytest.mark.parametrize(
    "client_api, advice",
    [
        ("3.2", "Ask the org's admin"),
        (None, "Ask the org's admin"),
        ("5.0", "Update TGZR"),
        ("4.0", None),
        ("4.7", None),
    ],
)
def test_incompatibility_compares_the_client_api_major_version(client_api, advice):
    from tgzr.edge.nice_client.ui import incompatibility

    message = incompatibility(_old_info("", client_api), "https://old.example")
    if advice is None:
        assert message is None
    else:
        assert message is not None and message.startswith("Old Org (https://old.example) runs tgzr 0.333, ")
        assert advice in message


@pytest.mark.parametrize("token", [None, "signed-in"])
async def test_an_org_of_another_version_says_so_instead_of_asking_to_sign_in(
    user: User, nc_live, issuer, monkeypatch, token
):
    url, _ids = nc_live
    from tgzr.edge.agent.client import BrokerTokenSource
    from tgzr.edge.nice_client.session import ClientSession

    agent = FakeAgent(token=issuer.token(sub="alice") if token else None)
    rt = client_runtime(url, None, agent=agent)
    session = rt.session = ClientSession(url, BrokerTokenSource(agent.client(), url), agent=rt.agent, timeout=10)
    monkeypatch.setattr(session, "public_info", lambda: _old_info(url))
    monkeypatch.setattr(session, "me", lambda: pytest.fail("/me of an org this client cannot use"))
    prepare(rt)
    build_ui(rt)
    await user.open("/apps/manage")
    await user.should_see("runs tgzr 0.333, which this client can't use", marker="org-incompatible")
    await user.should_not_see(marker="sign-in")
    assert agent.ops("/signin") == []


def test_public_info_needs_no_token_and_refuses_what_is_not_an_org():
    import httpx
    from tgzr.edge.nice_client.session import ClientSession, OrgUnavailable

    class NoToken:
        def access_token(self):
            pytest.fail("/info asked for a token")

    def session(response: httpx.Response) -> ClientSession:
        http = httpx.Client(transport=httpx.MockTransport(lambda _request: response))
        return ClientSession("https://org.example", NoToken(), http)  # type: ignore[arg-type]

    assert session(httpx.Response(200, json={"client_api": "4.0"})).public_info() == {"client_api": "4.0"}
    for bad in (
        httpx.Response(502, text="Bad gateway"),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[]),
    ):
        with pytest.raises(OrgUnavailable, match="no org answers"):
            session(bad).public_info()


async def test_an_error_after_the_sign_in_replaces_the_waiting_text(user: User, nc_live, monkeypatch, caplog):
    """2026-12-26: an unexpected /me answer left "Waiting for the sign-in in your browser..."."""
    url, _ids = nc_live
    agent = FakeAgent(token=None)
    from tgzr.edge.agent.client import BrokerTokenSource
    from tgzr.edge.nice_client.session import ClientSession

    rt = client_runtime(url, None, agent=agent)
    session = rt.session = ClientSession(url, BrokerTokenSource(agent.client(), url), agent=rt.agent, timeout=10)
    prepare(rt)
    build_ui(rt)
    await user.open("/")
    await user.should_see(marker="signed-out")
    monkeypatch.setattr(session, "sign_in", lambda: None)
    monkeypatch.setattr(session, "signed_in", lambda: True)
    monkeypatch.setattr(session, "me", lambda: {"subject": "alice", "issuer": "x", "display_name": "Alice"})
    user.find(marker="sign-in").click()
    await user.should_see("Signed in, but the org could not be opened: KeyError: 'member'", marker="retry-error")
    await user.should_not_see(marker="sign-in-cancel")
    assert "signed in, but the org could not be opened" in caplog.text  # with its traceback
    caplog.clear()  # expected: NiceGUI's user fixture fails a test that logged an error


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


async def test_signing_out_closes_the_drawers_without_changing_the_panel_states(user: User, started, monkeypatch):
    rt, _ids, app, _seen, _agent = started
    await user.open("/apps/ctxapp")
    await user.should_see(marker="ctxapp-entity")
    [left] = user.find(marker="shell-left").elements
    [right] = user.find(marker="shell-right").elements
    user.find(marker="toggle-right_drawer").click()
    state = rt.require_apps().shell.panels(app)
    assert left.value and right.value and state.right_drawer
    before = (state.header, state.left_drawer, state.right_drawer)

    monkeypatch.setattr(rt.session, "sign_out", lambda: None)
    monkeypatch.setattr(rt.session, "signed_in", lambda: False)  # signed out from now on
    user.find(marker="sign-out").click()
    await user.should_see(marker="signed-out")
    assert not left.value and not right.value  # closed, not only hidden
    assert (state.header, state.left_drawer, state.right_drawer) == before  # not remembered


async def test_the_user_card_sets_the_presence_mode_and_silences_notifications(user: User, started, monkeypatch):
    rt, _ids, app, _seen, _agent = started
    modes: list[tuple] = []
    monkeypatch.setattr(rt.session, "live_set_presence", lambda mode, until=None: modes.append((mode, until)))
    assert rt.live is not None and rt.live.session is rt.session
    await user.open("/apps/ctxapp")
    await user.should_see(marker="presence-modes")
    user.find(marker="presence-focused-4").click()
    await user.should_see("until")
    assert modes and modes[-1][0] == "focused" and modes[-1][1] > time.time() + 3.9 * 3600

    sent: list[str] = []
    from tgzr.edge.nice_client.host import ClientHost

    host = ClientHost(app)
    monkeypatch.setattr(host.impl, "notify", lambda title, body="", urgency="normal": sent.append(title))
    host.notify("before")
    user.find(marker="silence-1").click()
    await user.should_see(marker="silence-resume")
    assert rt.notifications_silenced()
    host.notify("while silenced")
    user.find(marker="silence-resume").click()
    await user.should_see(marker="silence-1")
    host.notify("after")
    assert sent == ["before", "after"]


async def test_the_user_chooses_their_name_in_the_user_card(user: User, started):
    rt, *_ = started
    known = rt.session.me_cached()
    before = known["display_name"]
    await user.open("/apps/ctxapp")
    for typed, shown in (("Alice in Paris", "Alice in Paris"), ("", before)):
        await user.should_see(marker="display-name-edit", retries=60)
        user.find(marker="display-name-edit").click()
        await user.should_see(marker="display-name-input", retries=20)
        [box] = user.find(marker="display-name-input").elements
        box.set_value(typed)
        user.find(marker="display-name-save").click()
        await until(lambda s=shown: rt.session.profile().display_name == s, timeout=10)
        await user.should_see(shown, marker="display-name", retries=60)
        await user.should_not_see(marker="display-name-dialog", retries=20)
    assert rt.session.me_cached() is known  # the same sign-in


def test_sync_avatar_sets_the_oidc_picture_once():
    from tgzr.edge.nice_client.session import Profile
    from tgzr.edge.nice_client.ui import sync_avatar
    from tgzr.orgs.contract.builtins.avatar import AvatarRow

    class S:
        stored: str | None = None
        commands = 0

        def query(self, ref, params):
            return [AvatarRow(member="m1", picture=self.stored)]

        def command(self, ref, payload):
            self.commands += 1
            self.stored = payload.picture

    s = S()
    profile = Profile(subject="x", member="m1", picture="https://id.example/me.png")
    assert sync_avatar(s, profile) == "https://id.example/me.png"
    assert sync_avatar(s, profile) == "https://id.example/me.png"
    assert s.commands == 1
    assert sync_avatar(s, Profile(subject="x", picture="https://id.example/me.png")) == "https://id.example/me.png"


def paged_app(name: str) -> NiceApp:
    app = NiceApp(name, title=name.title())

    @app.page("/", title="Main")
    def index(at: str = "") -> None:
        ui.label(f"{name} at {at or 'main'}").mark("where")
        ui.button("Select", on_click=lambda: push_address(app.url("/?at=picked"))).mark("select")

    @app.page("/thing/{key}")
    def thing(key: str, part: str = "") -> None:
        ui.label(f"{name} thing {key} {part}").mark("where")

    return app


async def test_the_app_switcher_returns_where_each_app_was_left(user: User, nc_live, issuer):
    url, _ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[paged_app("one"), paged_app("two")], agent=FakeAgent())
    prepare(rt)
    build_ui(rt)
    shell = rt.require_apps().shell

    def double_click() -> None:
        user.find(marker="nav-apps").trigger("dblclick")

    await user.open("/")
    await user.should_see(marker="apps-one")
    double_click()  # no app was shown yet: nothing
    await user.should_see(marker="apps-one")
    await user.open("/apps/one/thing/a?part=b")
    await user.should_see("one thing a b")
    await user.open("/apps/two")
    await user.should_see("two at main")
    user.find(marker="select").click()  # its address changes in place
    await until(lambda: shell.address(rt.require_apps().get_app("two")) == "/apps/two/?at=picked")

    user.find(marker="switch-one").click()
    await user.should_see("one thing a b")
    user.find(marker="switch-two").click()
    await user.should_see("two at picked")
    double_click()  # between the last two, both ways
    await user.should_see("one thing a b")
    double_click()
    await user.should_see("two at picked")

    [menu] = user.find(marker="app-switcher").elements
    assert menu.props["auto-close"]  # the browser closes it: the items are drawn again by the page they open
    user.find(marker="nav-home").click()  # Home does not count
    await user.should_see(marker="apps-one")
    double_click()
    await user.should_see("two at picked")
    double_click()
    await user.should_see("one thing a b")
    rt.document_push.stop()
    rt.document_sync.cancel()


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


async def test_updates_page_asks_for_the_missing_approval_first(user: User, started):
    rt, _ids, _app, _seen, agent = started
    rt.lock_hash = "L1"
    url = "https://pi.example/own/beta"
    row: dict = {
        "org": rt.org_url,
        "pending": None,
        "ui_failed": {"L2": "which you have not approved on this computer"},
        "ui_approvals": {"L2": [{"name": "own", "url": url}]},
        "ui_org_lock": "L2",
        "ui_target": "L2",
    }
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    answers: list = [(409, {"error": "no desktop window is attached"}), (200, {"approved": False, "lock_hash": None})]

    def ask(body):
        if answers:
            return answers.pop(0)
        row.update(ui_failed={}, ui_approvals={})  # approved: the agent builds it
        return 200, {"approved": True, "lock_hash": "L2"}

    agent.extra["/policy/ask-approval"] = ask
    await user.open("/apps/manage/updates")
    await user.should_see(url, marker="updates-approval-index", retries=60)
    await user.should_not_see(marker="updates-failed")
    await user.should_not_see(marker="updates-restart")
    user.find(marker="updates-approve").click()
    await user.should_see(f"tgzr approve {url}", marker="updates-message", retries=30)  # no window to ask
    user.find(marker="updates-approve").click()
    await user.should_see("keeps running the current version", marker="updates-message", retries=30)
    user.find(marker="updates-approve").click()
    await user.should_see(marker="updates-building", retries=30)
    await user.should_not_see(marker="updates-approval")
    await user.should_not_see(marker="updates-restart")
    row["pending"] = "L2"
    await user.should_see(marker="updates-restart", retries=60)  # the page follows the agent
    await user.should_not_see(marker="updates-building")
    assert agent.ops("/policy/ask-approval") == [{"org": rt.org_url}] * 3


async def test_the_attention_page_explains_the_badge(user: User, started):
    """Manage > Attention: the badge's number and each module's part (org.attention)."""
    await user.open("/apps/manage/attention")
    await user.should_see(marker="attention-total", retries=60)
    assert user.find(marker="attention-total").elements.pop().text == "0"
    await user.should_see(marker="attention-row-tasks")  # the tasks module counts open tasks assigned to you
    assert user.find(marker="attention-count-tasks").elements.pop().text == "0"
    user.find(marker="attention-refresh").click()
    await user.should_see(marker="attention-row-tasks", retries=60)


async def test_org_relations_page_lists_relations_and_permissions(user: User, started):
    """Manage > Org relations (V3-D84): the relations on org:self and what they grant, read-only."""
    await user.open("/apps/manage/org_relations")
    await user.should_see(marker="org-relations", retries=60)
    table = user.find(marker="org-relations").elements.pop()
    relations = {row["relation"]: row for row in table.rows}
    assert {"admin", "member"} <= set(relations)
    assert relations["admin"]["grants"] == "every permission"
    await user.should_see(marker="org-permissions")


async def test_blobs_page_shows_the_store(user: User, started):
    """The live test org keeps no blobs: the page says so (the content is tested in the
    org's admin UI tests, which share tgzr.libs.nice.controls.blob_views)."""
    await user.open("/apps/manage/blobs")
    await user.should_see(marker="blobs-off", retries=50)


@pytest.mark.parametrize(("status", "says"), [(404, "The org refused"), (403, "needs the org:blobs:read permission")])
async def test_blobs_page_explains_a_refusal(user: User, started, monkeypatch, status, says):
    from types import SimpleNamespace

    from tgzr.edge.nice_client.session import ClientSession, QueryFailed

    def refused(self, ref, params=None, **kw):
        raise QueryFailed("refused", SimpleNamespace(status=status))

    monkeypatch.setattr(ClientSession, "q", refused)
    await user.open("/apps/manage/blobs")
    await user.should_see(says, marker="blobs-error", retries=50)
