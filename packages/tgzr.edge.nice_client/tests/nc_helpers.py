"""Helpers of tgzr.edge.nice_client's tests (a unique module name: tests run
from the repository root with every package's tests/ on sys.path).

* :class:`FakeAgent`: an agent API (``httpx.MockTransport``) recording what
  the client asks: ``/clients/ready``, ``/clients/host``, ``/run``, tokens...
* :func:`client_runtime`: a :class:`ClientRuntime` with its apps set up, for a
  live org (``tgzr.orgs.org``'s ``live_org`` fixture) and a token.
* :func:`entity_menu_elsewhere`: the actions an app nobody knows gets in its entities' menu.
* :func:`seed_entities`: a project ``PX`` with tasks ``T1`` and ``T2``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from typing import Any

import httpx
from tgzr.edge.agent.client import AgentClient
from tgzr.edge.nice_client.agent import ClientAgent
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.plugins import LoadedPlugin, PluginReport
from tgzr.edge.nice_client.runtime import ClientRuntime
from tgzr.edge.nice_client.session import ClientSession
from tgzr.edge.nice_client.ui_env import UiEnvironment
from tgzr.orgs.connect import StaticToken, person_of


class FakeAgent:
    """The agent's local API as a client process sees it."""

    def __init__(self, token: str | None = "tok", *, desktop: bool = True) -> None:
        self.token = token
        self.desktop = desktop
        self.calls: list[tuple[str, str, Any]] = []
        self.host_answers: dict[str, Any] = {"pick_files": ["C:/a.png", "C:/b.png"], "pick_folder": "C:/work"}
        self.extra: dict[str, Callable[[Any], tuple[int, Any]]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.raw_path.decode().split("?")[0]  # quoted, as the agent receives it
        self.calls.append((request.method, path, body))
        if path in self.extra:
            status, payload = self.extra[path](body)
            return httpx.Response(status, json=payload)
        if path.startswith("/tokens/"):
            if self.token is None:
                return httpx.Response(401, json={"error": "not signed in to this org"})
            return httpx.Response(200, json={"access_token": self.token})
        if path == "/tokens/invalidate":
            return httpx.Response(200, json={})
        if path == "/health":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "version": "9.1",
                    "versions": {
                        "tgzr.edge.desktop_qt": "9.1",
                        "tgzr.edge.agent": "9.1",
                        "tgzr.edge.home_manager": "9.1",
                    },
                    "python": "3.12.3",
                },
            )
        if path == "/clients/ready":
            return httpx.Response(200, json={"ok": True})
        if path == "/clients/host":
            if not self.desktop:
                return httpx.Response(409, json={"error": "no desktop window is attached"})
            return httpx.Response(200, json={"result": self.host_answers.get(body["op"])})
        if path == "/run":
            return httpx.Response(200, json={"id": "r1", "pid": 42, "argv": body["argv"], "note": ""})
        if path == "/environments":
            return httpx.Response(
                200, json={"environments": [{"hash": "abc", "kind": "venv", "size_mb": 12, "pinned": False}]}
            )
        if path in ("/signin", "/signout"):
            return httpx.Response(200, json={"org": body["org"], "signed_in": path == "/signin"})
        if path == "/clients":
            return httpx.Response(
                200,
                json={
                    "clients": [
                        {"org": "https://a.test", "name": "A", "state": "running", "badge": 2, "signed_in": True},
                        {"org": "https://b.test", "name": "B", "state": "stopped", "badge": None, "signed_in": False},
                    ]
                },
            )
        return httpx.Response(404, json={"error": f"no route {path}"})

    def client(self) -> AgentClient:
        return AgentClient(
            "http://agent.test", "secret", http=httpx.Client(transport=httpx.MockTransport(self.handler))
        )

    def ops(self, path: str) -> list[Any]:
        return [b for _m, p, b in self.calls if p == path]


def entity_menu_elsewhere(*apps: Any, action_packages: Iterable[Any] = ()) -> set[str]:
    """The actions of ``apps`` offered in ``elsewhere.entity``, the entity menu of an app they do not
    know (``*.entity``); none may be in an ``entity`` context about something else."""
    elsewhere, other = NiceApp("elsewhere"), NiceApp("other")
    menu = elsewhere.action_context("entity", kind="menu", item=EntityRef)
    not_an_entity = other.action_context("entity", kind="menu", item=str)
    report = PluginReport(loaded=[LoadedPlugin(app, "test", "test", "0") for app in (*apps, elsewhere, other)])
    manager = NiceAppManager(report, action_packages=action_packages)
    manager.setup(org_url="https://org.test")
    assert manager.actions.candidates(not_an_entity) == []
    return {a.full_id for a in manager.actions.candidates(menu)}


def client_runtime(
    org_url: str,
    token: str | None,
    *,
    agent: FakeAgent | None = None,
    plugins: Iterable[Any] = (),
    window: str = "browser",
    desktop: bool = False,
    home: Any = None,
    lock_hash: str = "",
) -> ClientRuntime:
    """A runtime whose session uses ``token`` (None: no session), its apps set up. It is the
    person's the token says, as the real client's."""
    client_agent = ClientAgent(agent.client(), org_url) if agent is not None else None
    session = ClientSession(org_url, StaticToken(token), agent=client_agent, timeout=10) if token else None
    if client_agent is not None:
        client_agent.session = session
    rt = ClientRuntime(
        org_url=org_url,
        session=session,
        agent=client_agent,
        window=window,
        desktop=desktop,
        home=home,
        person=person_of(token) if token else None,
        lock_hash=lock_hash,
    )
    rt.ui_env = UiEnvironment(rt)
    report = PluginReport(loaded=[LoadedPlugin(app, "test", "test", "0") for app in plugins])
    NiceAppManager(report).setup(rt)
    return rt


def seed_entities(org: Any) -> dict[str, str]:
    """``PX`` (project) with tasks ``T1`` and ``T2``; returns code -> id."""
    from tgzr.orgs.org.auth import system_principal

    a = system_principal("test")
    org.seed_entity_types()
    org.seed_access()
    ids: dict[str, str] = {}
    ids["PX"] = org.commands.execute(a, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
    for code in ("T1", "T2"):
        res = org.commands.execute(
            a, "entities.Entity", "create", {"type": "task", "code": code, "parent_id": ids["PX"]}
        )
        ids[code] = res.aggregate_id
    wait_projection(org, "entities.tree", res.position)
    return ids


def wait_projection(org: Any, name: str, position: int, timeout: float = 5.0) -> None:
    runner = org.projections.get(name)
    if org.followers.running:
        assert runner.wait_for(position, timeout)
    else:
        runner.catch_up()


async def until(check: Callable[[], Any], timeout: float = 5.0) -> None:
    import asyncio

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        await asyncio.sleep(0.05)
    assert check()


def wait_until(check: Callable[[], Any], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    assert check()
