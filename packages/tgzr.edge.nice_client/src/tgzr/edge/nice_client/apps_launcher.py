"""The builtin ``apps`` app: the default launcher, a card per app with a main
page. It is the client's ``/`` until an app calls
``app.context.shell.set_launcher_app(name)``."""

from __future__ import annotations

import logging

from nicegui import ui
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.runtime import io
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed

log = logging.getLogger(__name__)


def build_app() -> NiceApp:
    app = NiceApp(
        "apps",
        title="Apps",
        description="Every installed app.",
        icon="apps",
        layout=ShellLayout(left_drawer=Panel(open=False, toggle=False)),
    )

    def launchable() -> list[NiceApp]:
        """The apps a user can open: those with a main page, except this one."""
        return [a for a in app.context.manager.with_main_page() if a is not app]

    async def greeting() -> str:
        session = app.context.session
        name = ""
        if session is not None:
            try:
                name = (await io(session.profile)).display_name
            except (NotSignedIn, OrgUnavailable, QueryFailed) as e:
                log.info("no name to greet: %s", e)
        return f"Hello, {name}" if name else "Hello"

    @app.page("/", title="Apps")
    async def index() -> None:
        ui.label(await greeting()).classes("text-3xl font-light").mark("apps-hello")
        entity = app.context.entity
        if entity is not None:
            ui.label(f"Context: {entity.label}").classes("opacity-70").mark("apps-context")
        ui.label("Apps").classes("text-2xl").mark("apps-title")
        found = launchable()
        if not found:
            ui.label("No app with a page is installed.").classes("opacity-70").mark("no-apps")
            return
        with ui.row().classes("gap-4 flex-wrap"):
            for a in found:
                with ui.link(target=a.url()).classes("no-underline text-inherit").mark(f"apps-{a.name}"):
                    with ui.card().classes("w-64 h-full gap-2 cursor-pointer"):
                        with ui.row().classes("items-center gap-2 no-wrap"):
                            ui.icon(a.icon).classes("text-2xl")
                            ui.label(a.title).classes("text-lg")
                        if a.description:
                            ui.label(a.description).classes("opacity-70 text-sm")

    return app
