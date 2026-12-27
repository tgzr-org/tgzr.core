"""The ``NiceApp``, what it knows of the user's wallet, and the daily claim.

The wallet is in the org's **points org** (``points_client.status``): this org, or a linked one
reached with the user's own identity through the link's ``points_client`` connection.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Literal

from nicegui import background_tasks, run
from pydantic import BaseModel
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.host import Host
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.modules.points import contract as points
from tgzr.orgs.modules.points_client import contract as client

log = logging.getLogger("tgzr.edge.nice_apps.points")

READ_EVERY = 60.0  # seconds: the points org tells nothing when someone boosts the user, so it is asked
HEADER_READ_EVERY = 300.0  # seconds: the header is always there, for everybody: it asks less often
ARRIVE = (0, 3, 5, 8, 10)  # seconds before each try to reach the points org after a sign-in
CLAIM_EVERY = 1800.0  # seconds: a client that stays open gets the next day's points too


class Preferences(BaseModel):
    notify: bool = True  # say it when points are earned
    in_header: bool = True  # the small gauge, on every page


app = NiceApp(
    "points",
    title="Boost & Trust",
    description="Earn boosts, give them to people, and spend the trust they gave you.",
    icon="rocket_launch",
    client_api=">=4,<5",
)
preferences = app.document("preferences", Preferences)
host = app.require(Host)


class PointsError(Exception):
    """Why points cannot be used now, in words for people."""


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.version = 0  # moves on every change: pages and widgets follow it
        self.status: client.Status | None = None
        self.wallet: points.WalletInfo | None = None
        self.kinds: dict[str, points.KindInfo] = {}
        self.error = ""
        self.read_at = 0.0  # monotonic
        self.opened: tuple[str, Any] | None = None  # the points org's url, its session
        self.me: dict[str, Any] | None = None  # who signed in: another object at each sign-in
        # The header celebrates each sign-in once: "soon" until the wallet is there, then "now".
        self.greet: Literal["", "soon", "now"] = ""

    def changed(self) -> None:
        self.version += 1


state = State()


def current_preferences() -> Preferences:
    try:
        return preferences.load()
    except DocumentInvalid as e:
        log.warning("points: using the default preferences: %s", e)
        return Preferences()


@preferences.on_change
def _preferences_changed(_value: Preferences) -> None:  # on another machine: what is shown follows
    state.changed()


def set_preferences(**values: Any) -> None:
    preferences.save(current_preferences().model_copy(update=values))
    state.changed()


def session() -> Any:
    found = app.context.session
    if found is None:
        raise PointsError("Sign in to your org first.")
    return found


def in_words(e: Exception) -> str:
    return str(e) if isinstance(e, PointsError | ProblemError) else f"The points org did not answer: {e}"


# -- the points org (all blocking) -----------------------------------------------------------------


def read_status() -> client.Status:
    state.status = session().query(client.status, {})
    return state.status


def points_org() -> tuple[Any, client.Status]:
    """``(session, status)`` of the points org; raises :class:`PointsError` when it cannot be used."""
    status = read_status()
    if status.state != "ready":
        raise PointsError(status.message)
    if status.here:
        return session(), status
    if state.opened is None or state.opened[0] != status.url:
        agent = app.context.agent
        if agent is None:
            raise PointsError("Your points are in another org: open this app from TGZR to reach it.")
        state.opened = (status.url, agent.connection(status.url, app=client.CONNECTION))
    return state.opened[1], status


def refresh() -> None:
    """Read the wallet again; what went wrong is in ``state.error``."""
    before = (state.wallet, state.kinds, state.error)
    state.read_at = time.monotonic()
    try:
        org, _status = points_org()
        kinds, wallet = org.query(points.kinds, {}), org.query(points.wallet, {})
        state.kinds, state.wallet, state.error = {k.name: k for k in kinds}, wallet, ""
    except Exception as e:  # noqa: BLE001 - shown on the page and the widget
        log.info("points: %s", e)
        state.wallet, state.error = None, in_words(e)
    if (state.wallet, state.kinds, state.error) != before:
        state.changed()


def refresh_now_and_then() -> None:
    """:func:`refresh`, at most every :data:`READ_EVERY` seconds for all the pages of this client."""
    if time.monotonic() - state.read_at >= READ_EVERY * 0.9:
        refresh()


def claim_all() -> list[tuple[points.RuleInfo, points.KindInfo]]:
    """Claim what every earning rule gives now; the rules that gave something."""
    refresh()
    if state.wallet is None:
        return []
    org, _status = points_org()
    earned = []
    for rule in state.wallet.rules:
        if rule.available <= 0:
            continue
        try:
            org.command(points.claim, {"rule": rule.name})
        except ProblemError as e:  # claimed a moment ago on another machine
            log.info("points: %s: %s", rule.name, e)
            continue
        earned.append((rule, state.kinds[rule.kind]))
    if earned:
        refresh()
    return earned


async def claim() -> None:
    try:
        earned = await run.io_bound(claim_all)
    except Exception as e:  # noqa: BLE001 - tried again later
        log.info("points: nothing claimed: %s", e)
        return
    if state.greet == "soon" and state.wallet is not None:
        state.greet = "now"
        state.changed()
    if not earned or not current_preferences().notify:
        return
    for rule, kind in earned:
        try:
            host.get().notify(f"+{rule.available} {kind.title.lower()}", rule.title)
        except Exception as e:  # noqa: BLE001 - no window to notify: the wallet still shows it
            log.info("points: no notification: %s", e)


async def arrive() -> bool:
    """Read and claim right after a sign-in, and not at the next regular time; False: nobody signed
    in since the last call. Signing in does not load the page again, so ``@app.connect`` alone would
    miss it: the header asks too."""
    try:
        me = await run.io_bound(lambda: session().me_cached())
    except Exception as e:  # noqa: BLE001 - not signed in, or the org is down
        log.info("points: %s", e)
        return False
    if me is state.me:
        return False
    state.me, state.greet = me, "soon"
    state.wallet, state.status, state.opened, state.error = None, None, None, ""  # of who was there before
    state.changed()

    async def tries() -> None:
        for wait in ARRIVE:
            await asyncio.sleep(wait)
            if state.me is not me:
                return
            await claim()
            if state.greet != "soon" or (state.status is not None and state.status.state == "not_chosen"):
                return

    background_tasks.create(tries(), name="points after a sign-in")
    return True


@app.connect
async def _connected() -> None:
    if not await arrive():
        await claim()


@app.startup
async def _each_day() -> None:
    async def loop() -> None:
        while True:
            await asyncio.sleep(CLAIM_EVERY)
            await claim()

    background_tasks.create(loop(), name="points daily claim")
