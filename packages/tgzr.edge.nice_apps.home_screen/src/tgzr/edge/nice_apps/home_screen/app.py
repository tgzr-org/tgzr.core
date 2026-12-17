"""The ``home_screen`` app: the client's launcher (its ``/``), its user
document and its process-wide state. The pages are in :mod:`.home_page` and
:mod:`.preferences_page`, the app shortcut widget in :mod:`.widgets`."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from tgzr.edge.nice_apps.home_screen.model import HomeScreens, default_dock, default_layout
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.user_documents import DocumentInvalid

log = logging.getLogger("tgzr.edge.nice_apps.home_screen")

app = NiceApp(
    "home_screen",
    title="Home",
    description="Your home screen: a dock and screens of app widgets.",
    icon="home",
    client_api=">=3.3,<4",  # 3: the context widget reads app.context.entity; 3.3: Add to Home Screen
    # The header hidden (its toggle icon shows it), no left drawer toggle: the home is all widgets.
    layout=ShellLayout(left_drawer=Panel(open=False, toggle=False)),
)

# The layout, kept for the user and synced to their other machines (D62).
home_screens = app.document("home_screens", HomeScreens)

# Declared in widgets.py.
SHORTCUT = app.widget_id("app")  # widget:home_screen:app
CLOCK = app.widget_id("clock")
HELP = app.widget_id("help")
PREFERENCES = app.widget_id("preferences")
NOT_LAUNCHABLE = {"apps", app.name}  # the builtin app list (this app replaces it), and this app
LAST = ("manage",)  # the client's own Manage app: after the installed apps


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.revision = 0  # counts the layout's changes: open pages follow it
        self.local_path: Path | None = None
        self.last_screen: str | None = None  # this machine's last shown screen (not synced)
        self.pending_edit: set[str] = set()  # client ids: enter edit mode when the home page is built

    def load_local(self, path: Path | None) -> None:
        self.local_path = path
        if path is None or not path.exists():
            return
        try:
            self.last_screen = json.loads(path.read_text()).get("screen")
        except (OSError, ValueError, AttributeError) as e:
            log.warning("home screen: ignoring %s: %s", path, e)

    def remember_screen(self, screen_id: str) -> None:
        if screen_id == self.last_screen:
            return
        self.last_screen = screen_id
        if self.local_path is None:
            return
        try:
            self.local_path.parent.mkdir(parents=True, exist_ok=True)
            self.local_path.write_text(json.dumps({"screen": screen_id}))
        except OSError as e:
            log.warning("home screen: cannot write %s: %s", self.local_path, e)


state = State()


@app.setup
def become_the_launcher() -> None:
    """The client's ``/`` is this app's main page."""
    app.context.shell.set_launcher_app(app.name)
    apps_dir = app.context.runtime.apps_dir()
    state.load_local(apps_dir / app.name / "local.json" if apps_dir is not None else None)


@home_screens.on_change
def changed_elsewhere(value: HomeScreens) -> None:
    """Another machine changed the layout; open pages follow ``state.revision``."""
    state.revision += 1


def launchable_apps() -> list[str]:
    """The apps a shortcut can open: those with a main page, except the builtin
    app list and this one; Manage comes after the installed apps."""
    names = [a.name for a in app.context.manager.with_main_page() if a.name not in NOT_LAUNCHABLE]
    return [n for n in names if n not in LAST] + [n for n in LAST if n in names]


def current_layout() -> tuple[HomeScreens, str | None]:
    """The user's layout (the default one until they change it), and why the
    stored one cannot be used, if it cannot."""
    try:
        doc, error = home_screens.load(), None
    except DocumentInvalid as e:
        log.warning("home screen: using the default layout: %s", e)
        doc, error = HomeScreens(), str(e)
    if not doc.screens:
        doc = default_layout(
            launchable_apps(), SHORTCUT, base=doc, dock=default_dock(doc.dock_columns, HELP, CLOCK, PREFERENCES)
        )
    return doc, error


def save_layout(doc: HomeScreens) -> None:
    """Save the whole layout: here at once, then synced by the client."""
    home_screens.save(doc)
    state.revision += 1


def revert_layout() -> None:
    home_screens.delete()
    state.revision += 1
