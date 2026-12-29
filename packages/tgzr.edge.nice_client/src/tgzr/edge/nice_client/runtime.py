"""``ClientRuntime``: everything one client process holds, as instance state.

V2 kept these in module-level globals set by ``create_app``; client API 3
makes them one object, built by :func:`tgzr.edge.nice_client.cli.main` (or a
test) and handed to the app manager, so apps reach it as
``app.context.runtime`` and two runtimes (two tests) never share state.
"""

from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nicegui import run, ui
from tgzr.edge.nice_client.context import ContextState
from tgzr.edge.nice_client.session import NotAMember, NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.orgs.connect.home import org_apps_dir, org_slug, person_apps_dir

if TYPE_CHECKING:
    from tgzr.edge.nice_client.agent import ClientAgent
    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.live import LiveClient
    from tgzr.edge.nice_client.session import ClientSession
    from tgzr.edge.nice_client.ui_env import UiEnvironment
    from tgzr.edge.nice_client.user_documents import DocumentPush, DocumentSync
    from tgzr.libs.nice.branding.base import Branding
    from tgzr.libs.nice.tools.themes import ThemeManager

__all__ = ["MODULES_TTL", "POLL_INTERVAL", "SIGNED_OUT", "TITLE", "ClientRuntime", "WindowMode", "io"]

TITLE = "TGZR"
SIGNED_OUT = "/signed-out"
POLL_INTERVAL = 1.0  # seconds: how often pages check for changes made by background threads
MODULES_TTL = 30.0  # seconds: how long the org's module list is kept (modules may be installed meanwhile)

WindowMode = str  # "none" (served for the desktop), "browser" (development), "headless" (--no-ui)


async def io(fn: Any, *args: Any) -> Any:
    return await run.io_bound(fn, *args)


@dataclass
class ClientRuntime:
    """One org's client: its session, agent, apps and UI services."""

    org_url: str
    session: ClientSession | None = None
    agent: ClientAgent | None = None
    home: Path | None = None  # the tgzr home (TGZR_HOME); None in tests: documents in memory
    # Who this process is for (person.py): whoever was signed in when it started, None for nobody.
    person: str | None = None
    window: WindowMode = "browser"
    desktop: bool = False  # a desktop window shows this client (TGZR_DESKTOP=1): Host kind "desktop"
    lock_hash: str = ""  # the UI environment this process runs in (TGZR_LOCK_HASH)
    dev_repo: str = ""  # the repository this process runs from (TGZR_DEV_REPO, tgzr --dev-repo)
    context: ContextState = field(default_factory=ContextState)
    apps: NiceAppManager | None = None
    document_sync: DocumentSync | None = None
    document_push: DocumentPush | None = None
    live: LiveClient | None = None  # the live channel (V3-D77), set by ui.prepare
    notifications_silenced_until: float | None = None  # the user card's silence (V3-D82): the Host drops them
    ui_env: UiEnvironment | None = None
    theme_manager: ThemeManager | None = None
    branding: Branding | None = None
    stop_notice: str = ""  # the head script that stops a page whose client stopped (D66)
    stop: Any = None  # callable: stop this process (Restart, /_tgzr/shutdown)
    _org_modules: tuple[float, dict[str, str]] | None = field(default=None, repr=False)
    # Effective settings read by app.context.settings (V3-D49): (entity id, key) -> values,
    # cleared when the org's settings change (the manage app follows settings.Value).
    settings_cache: dict[tuple[str | None, str], dict[str, Any]] = field(default_factory=dict, repr=False)

    def notifications_silenced(self) -> bool:
        until = self.notifications_silenced_until
        return until is not None and time.time() < until

    @property
    def host_kind(self) -> str:
        if self.window == "headless":
            return "headless"
        return "desktop" if self.desktop else "browser"

    @property
    def org_slug(self) -> str:
        return org_slug(self.org_url)

    def apps_dir(self) -> Path | None:
        """Where the apps keep the files of the person signed in, each in its own folder:
        ``<home>/orgs/<slug>/people/<person>/apps``. None without a home (tests) or while nobody
        is signed in: keep things in memory then. It never changes while the client runs."""
        if self.home is None or self.person is None:
            return None
        return person_apps_dir(self.home, self.org_url, self.person)

    def computer_apps_dir(self) -> Path | None:
        """Where the apps keep what belongs to the computer, shared by everybody who uses this
        home: ``<home>/orgs/<slug>/apps``. Never a person's data. None without a home."""
        return None if self.home is None else org_apps_dir(self.home, self.org_url)

    def require_session(self) -> ClientSession:
        if self.session is None:
            raise NotSignedIn("this client has no org session")
        return self.session

    def require_apps(self) -> NiceAppManager:
        if self.apps is None:  # pragma: no cover
            raise RuntimeError("the client's apps are not set up")
        return self.apps

    # -- page helpers -------------------------------------------------------------------

    def view(self) -> Any:
        """This window's ``ShellView`` (None before the root page built it)."""
        return getattr(ui.context.client, "tgzr_shell", None)

    def signed_out(self) -> None:
        v = self.view()
        if v is not None:
            v.show(None)
        ui.navigate.to(SIGNED_OUT)

    def read_org_modules(self) -> dict[str, str]:
        """The org's modules, namespace -> module version (``GET /info``), kept for
        :data:`MODULES_TTL` seconds. Blocking; raises the session's exceptions."""
        cached = self._org_modules
        if cached is not None and time.monotonic() - cached[0] < MODULES_TTL:
            return cached[1]
        info = self.require_session().org_info()
        modules = {str(m["namespace"]): str(m["version"]) for m in info.get("modules", [])}
        self._org_modules = (time.monotonic(), modules)
        return modules

    async def fetch(self, fn: Any, *args: Any) -> tuple[bool, Any]:
        """(ok, result) for a page. Not signed in: go to the signed-out page;
        the org down, or the user not a member: say so on the page."""
        try:
            return True, await io(fn, *args)
        except NotSignedIn:
            self.signed_out()
        except NotAMember as e:
            ui.label(f"You are signed in, but not a member of this org: {e}.").classes("text-negative").mark(
                "not-a-member"
            )
        except OrgUnavailable as e:
            ui.label(f"The org is unavailable: {e}").classes("text-negative").mark("unavailable")
        except QueryFailed as e:
            ui.label(f"The org refused: {e}").classes("text-negative").mark("refused")
        return False, None


def current_path() -> str:
    """The shown page's path, without query or fragment."""
    return urllib.parse.urlsplit(ui.context.client.sub_pages_router.current_path).path or "/"
