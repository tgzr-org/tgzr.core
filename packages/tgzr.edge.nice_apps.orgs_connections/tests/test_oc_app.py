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
def agent(user: User):
    agent = FakeAgent()
    agent.extra["/clients/https%3A%2F%2Fb.test/start"] = lambda body: (
        200,
        {"org": "https://b.test", "state": "running", "launch_url": "http://127.0.0.1:5555/?launch=x"},
    )
    agent.extra["/clients/https%3A%2F%2Fnew.test/start"] = lambda body: (
        200,
        {"org": "https://new.test", "state": "running", "launch_url": "http://127.0.0.1:6666/?launch=y"},
    )
    client_runtime("https://a.test", "tok", agent=agent, plugins=[oc_app], window="none", desktop=True)

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True

        ui.sub_pages(oc_app.context.manager.routes(enter))

    return agent


def host_ops(agent: FakeAgent) -> list:
    return [(b["op"], b["args"]) for b in agent.ops("/clients/host")]


async def test_lists_the_orgs_from_the_agent(user: User, agent):
    await user.open("/apps/orgs_connections")
    await user.should_see(marker="org-a.test")
    await user.should_see("Client: stopped", marker="org-state-b.test")
    await user.should_see("2", marker="org-badge-a.test")


async def test_open_starts_the_client_and_opens_its_link_through_the_host(user: User, agent):
    await user.open("/apps/orgs_connections")
    user.find(marker="org-open-b.test").click()
    await until(lambda: ("open", {"target": "http://127.0.0.1:5555/?launch=x"}) in host_ops(agent))
    assert agent.ops("/clients/https%3A%2F%2Fb.test/start") == [{"window": "browser", "wait": True}]


async def test_add_an_org(user: User, agent):
    await user.open("/apps/orgs_connections")
    user.find(marker="orgs-add-url").type("https://new.test/")
    user.find(marker="orgs-add").click()
    await until(lambda: ("open", {"target": "http://127.0.0.1:6666/?launch=y"}) in host_ops(agent))


async def test_sign_in_and_out(user: User, agent):
    await user.open("/apps/orgs_connections")
    user.find(marker="org-signin-b.test").click()
    await user.should_see("Signed in.", marker="orgs-message")
    user.find(marker="org-signout-b.test").click()
    await user.should_see("Signed out.", marker="orgs-message")
    assert agent.ops("/signin") == [{"org": "https://b.test"}] and agent.ops("/signout") == [{"org": "https://b.test"}]


async def test_a_refusal_is_explained(user: User, agent):
    agent.extra["/signin"] = lambda body: (403, {"error": "the user only"})
    await user.open("/apps/orgs_connections")
    user.find(marker="org-signin-b.test").click()
    await user.should_see("does not let this client", marker="orgs-message")
