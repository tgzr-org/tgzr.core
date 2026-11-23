"""The connections app: the home's orgs, from inside a client, on the agent's API.

=====================  ==============================================================
``@app.header``        a button on every page, leading to the app (not in a desktop
                       window: there the rail already lists the orgs)
``@app.page("/")``     ``/apps/orgs_connections``: one card per org of the home
                       (``GET /clients``: name, state, attention badge), with
                       **Open**, **Stop**, **Sign in** / **Sign out**, and a form to
                       add an org
=====================  ==============================================================

It is for ``tgzr --single`` and ``tgzr --web`` (development), where there is no
org rail. Every action is a call to the local agent (client API 3,
``app.context.agent``); nothing launches a launcher subprocess or reads its
output (V2 did).

**Open** asks the agent to start the org's client (``POST /clients/{org}/start``)
and opens its one-time launch link through the Host service (the desktop or
a new browser tab). **Add** is the same call with a new URL: the agent adds
the org to the home.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.host import Host, HostUnavailable

REFRESH = 3.0  # seconds: how often the orgs' states are asked again

app = NiceApp(
    "orgs_connections",
    title="Orgs Connections",
    description="The orgs you use from this computer: add one, open it, stop it, sign in or out.",
    icon="hub",
    client_api=">=3,<4",  # app.context.agent, the Host service
    layout=ShellLayout(left_drawer=Panel(open=False)),
)
host = app.require(Host)


class NoAgent(RuntimeError):
    """This client was not started by the TGZR agent."""


def _agent() -> Any:
    agent = app.context.agent
    if agent is None:
        raise NoAgent("this client was not started by TGZR: open it from TGZR to manage your orgs")
    return agent


@dataclass
class Actions:
    """What the page calls (each one blocking, run off the event loop); replaced in tests."""

    list: Callable[[], list[dict[str, Any]]] = lambda: _agent().clients()
    open: Callable[[str], dict[str, Any]] = lambda org: _agent().start_client(org, "browser")
    stop: Callable[[str], None] = lambda org: _agent().stop_client(org)
    sign_in: Callable[[str], None] = lambda org: _agent().client.sign_in(org)
    sign_out: Callable[[str], None] = lambda org: _agent().client.sign_out(org)


actions = Actions()


def _error(e: Exception) -> str:
    status = getattr(e, "status", 0)
    if status == 403:
        return "TGZR does not let this client do that: use the TGZR window (or the tgzr command)."
    return str(e)


@app.header
def header(shown: NiceApp, path: str) -> None:
    if app.context.runtime.host_kind == "desktop":
        return  # the desktop's rail lists the orgs
    ui.button(icon="hub", on_click=lambda: ui.navigate.to(app.url())).props("flat round dense").tooltip("Orgs").mark(
        "orgs-header"
    )


@app.page("/", title="Orgs")
async def index() -> None:
    ui.label("Your orgs").classes("text-2xl")
    message = ui.label("").mark("orgs-message")
    cards = ui.row().classes("gap-4 flex-wrap").mark("orgs-cards")
    this_org = app.context.org_url

    async def call(fn: Callable[..., Any], *args: Any) -> tuple[bool, Any]:
        try:
            return True, await run.io_bound(fn, *args)
        except Exception as e:  # noqa: BLE001 - say why on the page
            message.set_text(_error(e))
            return False, None

    async def refresh() -> None:
        ok, rows = await call(actions.list)
        if not ok:
            return
        cards.clear()
        with cards:
            if not rows:
                ui.label("No org yet: add one below.").classes("opacity-70").mark("orgs-none")
            for row in rows:
                card(row)

    def card(row: dict[str, Any]) -> None:
        org = str(row.get("org", ""))
        mark = org.split("://")[-1].replace("/", "_")
        with ui.card().classes("w-72 gap-1").mark(f"org-{mark}"):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.label(row.get("name") or org).classes("text-lg truncate")
                if row.get("badge"):
                    ui.badge(str(row["badge"]), color="red").mark(f"org-badge-{mark}")
                if org == this_org:
                    ui.chip("this one", icon="check").props("dense outline")
            ui.label(org).classes("text-xs opacity-70")
            ui.label(f"Client: {row.get('state', 'stopped')}").classes("text-sm").mark(f"org-state-{mark}")
            if row.get("message"):
                ui.label(row["message"]).classes("text-xs text-warning")
            with ui.row().classes("gap-1"):
                ui.button("Open", on_click=lambda o=org: open_org(o)).props("dense").mark(f"org-open-{mark}")
                if row.get("state") in ("running", "starting") and org != this_org:
                    ui.button("Stop", on_click=lambda o=org: stop(o)).props("dense flat").mark(f"org-stop-{mark}")
                ui.button("Sign in", on_click=lambda o=org: sign(o, True)).props("dense flat").mark(
                    f"org-signin-{mark}"
                )
                ui.button("Sign out", on_click=lambda o=org: sign(o, False)).props("dense flat").mark(
                    f"org-signout-{mark}"
                )

    async def open_org(org: str) -> None:
        if org == this_org:
            ui.navigate.to("/")
            return
        message.set_text(f"Starting {org}...")
        ok, answer = await call(actions.open, org)
        if not ok:
            return
        link = answer.get("launch_url")
        if not link:
            message.set_text(f"{org} did not start: {answer.get('message') or answer.get('state')}")
            return
        try:
            host.get().open(link)
        except HostUnavailable:
            ui.navigate.to(link, new_tab=True)
        message.set_text(f"{org} is open.")
        await refresh()

    async def stop(org: str) -> None:
        await call(actions.stop, org)
        await refresh()

    async def sign(org: str, signed_in: bool) -> None:
        message.set_text("Waiting for the sign-in in your browser..." if signed_in else "")
        ok, _ = await call(actions.sign_in if signed_in else actions.sign_out, org)
        if ok:
            message.set_text("Signed in." if signed_in else "Signed out.")
        await refresh()

    ui.label("Add an org").classes("text-lg mt-4")
    with ui.row().classes("items-end gap-2"):
        url = ui.input("Org URL", placeholder="https://acme.example").classes("w-80").mark("orgs-add-url")

        async def add() -> None:
            value = (url.value or "").strip().rstrip("/")
            if not value.startswith(("http://", "https://")):
                message.set_text("Give the org's address, starting with https://")
                return
            await open_org(value)

        ui.button("Add and open", icon="add", on_click=add).mark("orgs-add")
    await refresh()
    ui.timer(REFRESH, refresh)
