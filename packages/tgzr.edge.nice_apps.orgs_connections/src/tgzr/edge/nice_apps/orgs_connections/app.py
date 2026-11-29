"""The connections app: the home's orgs, from inside a client, on the agent's API.

=====================  ==============================================================
``@app.header``        a button on every page, leading to the app (not in a desktop
                       window: there the rail already lists the orgs)
``@app.page("/")``     ``/apps/orgs_connections``: one card per org of the home
                       (``GET /clients``: name, state, attention badge, signed in),
                       with **Open** and a ⋮ menu (Open in new window, Open in
                       browser, Sign in or Sign out, Stop), and a form to add an org
=====================  ==============================================================

It is for ``tgzr --single`` and ``tgzr --web`` (development), where there is no
org rail. Every action is a call to the local agent (client API 3,
``app.context.agent``); nothing launches a launcher subprocess or reads its
output (V2 did).

**Open**, in the desktop, opens ``tgzr://<org host>`` through the Host service:
the desktop shows the org in its window and starts its client; **Open in new
window** adds ``?window=new`` (a pop-out). **Open in browser** asks the agent to
start the org's client (``POST /clients/{org}/start``) and opens its one-time
launch link through the Host service (the system browser, or a new tab); it is
what **Open** does outside the desktop. **Add** opens a new URL: the org joins
the home. In the desktop the agent starts its client first (as the desktop would):
a ``tgzr://`` link names only the host, and the desktop keeps the scheme of an org
the agent knows, so an ``http://`` org is not taken for ``https://``.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.host import Host, HostUnavailable

REFRESH = 3.0  # seconds: how often the orgs' states are asked again
# What a card shows: the cards are redrawn only when one of these changes (a redraw
# replaces their elements, which breaks inspecting the page; memory_mb, pid... change
# on most polls and are not shown).
CARD_FIELDS = ("org", "name", "state", "badge", "message", "signed_in")


def card_data(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [tuple(row.get(k) for k in CARD_FIELDS) for row in rows]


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
    # A new org in the desktop: its client for the desktop window (window "none").
    add: Callable[[str], dict[str, Any]] = lambda org: _agent().start_client(org, "none")
    stop: Callable[[str], None] = lambda org: _agent().stop_client(org)
    sign_in: Callable[[str], None] = lambda org: _agent().client.sign_in(org)
    sign_out: Callable[[str], None] = lambda org: _agent().client.sign_out(org)


actions = Actions()


def org_link(org: str, *, new_window: bool = False) -> str:
    """The org's ``tgzr://`` deep link: the desktop shows it (``?window=new``: in its own window)."""
    netloc = urllib.parse.urlsplit(org).netloc or org
    return f"tgzr://{netloc}" + ("?window=new" if new_window else "")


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
    in_desktop = app.context.runtime.host_kind == "desktop"

    async def call(fn: Callable[..., Any], *args: Any) -> tuple[bool, Any]:
        try:
            return True, await run.io_bound(fn, *args)
        except Exception as e:  # noqa: BLE001 - say why on the page
            message.set_text(_error(e))
            return False, None

    shown: list[list[tuple[Any, ...]] | None] = [None]  # what the cards show now

    async def refresh() -> None:
        ok, rows = await call(actions.list)
        if not ok or rows is None:  # None: NiceGUI is stopping (run.io_bound)
            return
        data = card_data(rows)
        if data == shown[0]:
            return  # nothing a card shows changed: leave the page alone
        shown[0] = data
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
            with ui.card_section().classes("w-full").props("horizontal"):
                # A click on the org opens it (no Open button); the rest is in the menu.
                with (
                    ui.card_section()
                    .classes("cursor-pointer")
                    .on("click", lambda _e=None, o=org: open_org(o))
                    .mark(f"org-open-{mark}")
                ):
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
                    signed_in = row.get("signed_in")  # None: unknown (an older agent, a keyring error): offer both

                with ui.card_actions().props("vertical side"):
                    with ui.button(icon="more_vert").props("flat round dense").mark(f"org-menu-{mark}"):
                        with ui.menu():
                            if in_desktop:
                                ui.menu_item("Open in new window", lambda o=org: open_link(o, True)).mark(
                                    f"org-newwindow-{mark}"
                                )
                            ui.menu_item("Open in browser", lambda o=org: open_in_browser(o)).mark(
                                f"org-browser-{mark}"
                            )
                            if signed_in is not True:
                                ui.menu_item("Sign in", lambda o=org: sign(o, True)).mark(f"org-signin-{mark}")
                            if signed_in is not False:
                                ui.menu_item("Sign out", lambda o=org: sign(o, False)).mark(f"org-signout-{mark}")
                            if row.get("state") in ("running", "starting") and org != this_org:
                                ui.menu_item("Stop", lambda o=org: stop(o)).mark(f"org-stop-{mark}")

    async def open_org(org: str) -> None:
        """In the desktop: the org in its window; elsewhere: in the browser."""
        if org == this_org:
            ui.navigate.to("/")
            return
        if in_desktop:
            await open_link(org, False)
        else:
            await open_in_browser(org)

    async def open_link(org: str, new_window: bool) -> None:
        try:
            await run.io_bound(host.get().open, org_link(org, new_window=new_window))
        except HostUnavailable as e:
            message.set_text(str(e))
            return
        message.set_text(f"{org} opens in {'a new window' if new_window else 'TGZR'}.")

    async def open_in_browser(org: str) -> None:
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
            if in_desktop:
                # The agent learns the URL first: the tgzr:// link carries only the host.
                message.set_text(f"Adding {value}...")
                ok, _ = await call(actions.add, value)
                if not ok:
                    return
            await open_org(value)

        ui.button("Add and open", icon="add", on_click=add).mark("orgs-add")
    await refresh()
    ui.timer(REFRESH, refresh)
