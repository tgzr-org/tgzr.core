"""The Orgs Connections app on the agent's API (desktop.md: orgs_connections
works without scraping stdout): the real actions, against a fake agent API."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

import pytest
from nc_helpers import FakeAgent, client_runtime, until
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.orgs_connections import app as oc_app
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("orgs_connections", "tgzr.edge.nice_apps.orgs_connections:OrgsConnectionsPlugin", ENTRY_POINT_GROUP)


def test_the_client_accepts_it():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "orgs_connections"]
    assert declared == [EP.value]
    report = load_plugins([EP])
    assert report.refused == [] and report.loaded[0].app is oc_app


@pytest.fixture
def agent(user: User, request):
    desktop = getattr(request, "param", True)  # False: a browser client (tgzr --web), no desktop
    agent = FakeAgent()
    agent.extra["/clients/https%3A%2F%2Fb.test/start"] = lambda body: (
        200,
        {"org": "https://b.test", "state": "running", "launch_url": "http://127.0.0.1:5555/?launch=x"},
    )
    agent.extra["/clients/https%3A%2F%2Fnew.test/start"] = lambda body: (
        200,
        {"org": "https://new.test", "state": "running", "launch_url": "http://127.0.0.1:6666/?launch=y"},
    )
    if desktop:
        client_runtime("https://a.test", "tok", agent=agent, plugins=[oc_app], window="none", desktop=True)
    else:
        client_runtime("https://a.test", "tok", agent=agent, plugins=[oc_app], window="browser")

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True

        ui.sub_pages(oc_app.context.manager.routes(enter))

    return agent


def host_ops(agent: FakeAgent) -> list:
    return [(b["op"], b["args"]) for b in agent.ops("/clients/host")]


def rows(signed_in: bool | None):
    """``GET /clients`` with b.test's ``signed_in`` (None: the agent cannot read its keyring)."""
    a = {"org": "https://a.test", "name": "A", "state": "running", "signed_in": True}
    b = {"org": "https://b.test", "name": "B", "state": "running", "badge": None, "signed_in": signed_in}
    return lambda body: (200, {"clients": [a, b]})


def menu(user: User, item: str) -> None:
    user.find(marker="org-menu-b.test").click()
    user.find(marker=f"org-{item}-b.test").click()


async def test_lists_the_orgs_from_the_agent(user: User, agent):
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-a.test")
    await user.should_see("Client: stopped", marker="org-state-b.test")
    await user.should_see("2", marker="org-badge-a.test")


async def test_open_shows_the_org_in_the_desktop(user: User, agent):
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-open-b.test")
    user.find(marker="org-open-b.test").click()
    await until(lambda: ("open", {"target": "tgzr://b.test"}) in host_ops(agent))
    assert agent.ops("/clients/https%3A%2F%2Fb.test/start") == []  # the desktop starts it


@pytest.mark.parametrize("agent", [False], indirect=True)
async def test_outside_the_desktop_open_starts_the_client_in_the_browser(user: User, agent):
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-open-b.test")
    user.find(marker="org-open-b.test").click()
    await until(lambda: agent.ops("/clients/https%3A%2F%2Fb.test/start") == [{"window": "browser", "wait": True}])
    await user.should_see("https://b.test is open.", marker="orgs-message")
    user.find(marker="org-menu-b.test").click()
    await user.should_see(marker="org-browser-b.test")
    await user.should_not_see(marker="org-newwindow-b.test")  # a pop-out needs the desktop


async def test_a_click_on_the_org_opens_it_the_rest_is_in_the_menu(user: User, agent):
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-open-b.test")
    card = user.find(marker="org-b.test").elements.pop()
    buttons = [b for b in card.descendants() if isinstance(b, ui.button)]
    assert [b.props.get("icon") for b in buttons] == ["more_vert"]  # no Open button: only the menu


async def test_open_in_a_new_window(user: User, agent):
    await user.open("/apps/orgs_connections")
    menu(user, "newwindow")
    await until(lambda: ("open", {"target": "tgzr://b.test?window=new"}) in host_ops(agent))


async def test_open_in_browser_starts_the_client_and_opens_its_link_through_the_host(user: User, agent):
    await user.open("/apps/orgs_connections")
    menu(user, "browser")
    await until(lambda: ("open", {"target": "http://127.0.0.1:5555/?launch=x"}) in host_ops(agent))
    assert agent.ops("/clients/https%3A%2F%2Fb.test/start") == [{"window": "browser", "wait": True}]


async def test_add_an_org(user: User, agent):
    """The agent learns the whole URL before the desktop gets the tgzr:// link (host only):
    an http:// org stays http:// (it was taken for https://)."""
    agent.extra["/clients/http%3A%2F%2F127.0.0.1%3A8082/start"] = lambda body: (
        200,
        {"org": "http://127.0.0.1:8082", "state": "running", "launch_url": "http://127.0.0.1:7777/?launch=z"},
    )
    await user.open("/apps/orgs_connections")
    user.find(marker="orgs-add-url").type("http://127.0.0.1:8082/")
    user.find(marker="orgs-add").click()
    await until(lambda: ("open", {"target": "tgzr://127.0.0.1:8082"}) in host_ops(agent))
    assert agent.ops("/clients/http%3A%2F%2F127.0.0.1%3A8082/start") == [{"window": "none", "wait": True}]
    started = [p for _m, p, _b in agent.calls].index("/clients/http%3A%2F%2F127.0.0.1%3A8082/start")
    opened = [i for i, (_m, p, b) in enumerate(agent.calls) if p == "/clients/host" and b["op"] == "open"][-1]
    assert started < opened


@pytest.mark.parametrize("agent", [False], indirect=True)
async def test_add_an_org_outside_the_desktop_starts_it_in_the_browser(user: User, agent):
    await user.open("/apps/orgs_connections")
    user.find(marker="orgs-add-url").type("https://new.test/")
    user.find(marker="orgs-add").click()
    await until(lambda: agent.ops("/clients/https%3A%2F%2Fnew.test/start") == [{"window": "browser", "wait": True}])


async def test_sign_in_and_out(user: User, agent):
    agent.extra["/clients"] = rows(None)  # a keyring error: both offered
    await user.open("/apps/orgs_connections")
    menu(user, "signin")
    await user.should_see("Signed in.", marker="orgs-message")
    menu(user, "signout")
    await user.should_see("Signed out.", marker="orgs-message")
    assert agent.ops("/signin") == [{"org": "https://b.test"}] and agent.ops("/signout") == [{"org": "https://b.test"}]


@pytest.mark.parametrize(("signed_in", "shown", "hidden"), [(True, "signout", "signin"), (False, "signin", "signout")])
async def test_the_menu_offers_sign_in_or_sign_out(user: User, agent, signed_in, shown, hidden):
    agent.extra["/clients"] = rows(signed_in)
    await user.open("/apps/orgs_connections")
    user.find(marker="org-menu-b.test").click()
    await user.should_see(marker=f"org-{shown}-b.test")
    await user.should_not_see(marker=f"org-{hidden}-b.test")
    await user.should_see(marker="org-stop-b.test")  # running, not this org
    await user.should_not_see(marker="org-stop-a.test")  # this org


async def test_a_refusal_is_explained(user: User, agent):
    agent.extra["/signin"] = lambda body: (403, {"error": "the user only"})
    await user.open("/apps/orgs_connections")
    menu(user, "signin")
    await user.should_see("does not let this client", marker="orgs-message")


async def test_the_cards_are_redrawn_only_when_what_they_show_changes(user: User, agent, monkeypatch):
    import sys

    # the package's ``app`` is the NiceApp: patch the module itself
    monkeypatch.setattr(sys.modules["tgzr.edge.nice_apps.orgs_connections.app"], "REFRESH", 0.05)
    polls = []

    def clients(body, state="running"):
        polls.append(1)  # memory_mb (the poll count here) changes on every poll, and is not shown
        b = {"org": "https://b.test", "name": "B", "state": state, "memory_mb": len(polls), "signed_in": False}
        return 200, {"clients": [{"org": "https://a.test", "name": "A", "state": "running", "signed_in": True}, b]}

    agent.extra["/clients"] = clients
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-b.test")
    first = user.find(marker="org-b.test").elements.pop()
    await until(lambda: len(polls) >= 4)
    assert user.find(marker="org-b.test").elements.pop() is first  # the same elements: inspectable
    agent.extra["/clients"] = lambda body: clients(body, state="stopped")
    await user.should_see("Client: stopped", marker="org-state-b.test")
    assert user.find(marker="org-b.test").elements.pop() is not first
