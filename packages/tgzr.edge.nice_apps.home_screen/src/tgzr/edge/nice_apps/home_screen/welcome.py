"""The welcome: "Getting started" and its celebration.

* The clock shows "Welcome, <name>! Start here →" (the preferred username, else
  the display name) instead of the time while
  ``HomeScreens.show_welcome`` (on by default). It goes off once every step is
  ticked (the preferences page can show it again).
* The Welcome widget (``widget:home_screen:welcome``) is always there for whoever
  places it.

A click on either celebrates (the tile squashes, the home's tiles hop in a wave
from it, fireworks) and opens "Getting started": steps the user ticks when they
consider them done, each tick celebrated, the last one with fireworks.

A tick is saved without redrawing the home page (``save_here``): a redraw would
cut an effect short. The last one redraws it, so the clock shows the time.
Dialogs and timers live in the page's layout, which outlives the tiles.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from nicegui import ui
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.app import app, current_layout, save_layout
from tgzr.edge.nice_apps.home_screen.home_page import save_here
from tgzr.edge.nice_client.runtime import io
from tgzr.edge.nice_client.session import NotSignedIn, OrgUnavailable, QueryFailed
from tgzr.libs.nice.tools.juice import juice

log = logging.getLogger("tgzr.edge.nice_apps.home_screen")


@dataclass(frozen=True)
class Step:
    id: str
    label: str
    hint: str  # "{icon}" is where ``icon`` shows
    icon: str = ""


@dataclass(frozen=True)
class Link:
    label: str
    icon: str
    url: str


STEPS: tuple[Step, ...] = (
    Step("theme", "Pick a theme", "click {icon}", "palette"),
    Step("home", "Add an app or a widget to your home screen", "right click an empty space → Edit home screen"),
    Step("screen", "Add a second screen", "in the home screen's preferences"),
    Step("hub", "Install an app from the Hub", "click {icon}", "storefront"),
    Step("share", "Tell everyone how TGZR rocks ✨", "It would mean a lot to us."),
)

# The documentation and tutorials, once they exist: the dialog shows only these.
LINKS: tuple[Link, ...] = ()

CELEBRATED = "[data-tile]"  # the home's tiles (home_page.HomePage.tile): the wave's targets
DIALOG_DELAY = 0.75  # seconds: the fireworks first


def all_done(doc: model.HomeScreens) -> bool:
    return all(step.id in doc.welcome_steps for step in STEPS)


def celebrate(tile: ui.element) -> None:
    """The welcome's celebration from ``tile``, then "Getting started"."""
    fx = juice()
    fx.squash(tile)
    fx.wave(tile, CELEBRATED)
    fx.fireworks()
    with ui.context.client.layout:
        ui.timer(DIALOG_DELAY, getting_started, once=True)


def _clickable(tile: ui.element, label: str) -> None:
    tile.classes("cursor-pointer").props(f'role=button tabindex=0 aria-label="{label}"')
    tile.on("click", lambda: celebrate(tile))
    tile.on("keydown.enter", lambda: celebrate(tile))


def welcome_tile() -> bool:
    """The clock's welcome face, when the user's layout shows it (``False``: it does not, show
    the clock)."""
    doc, error = current_layout()
    if not doc.show_welcome or error:
        return False
    with (
        ui.element("div")
        .classes("relative w-full h-full flex flex-col items-center justify-center gap-1 rounded")
        .mark("home-welcome") as tile
    ):
        ui.element("div").classes("home-welcome-pulse")
        title = ui.label("Welcome!").classes("text-xl font-bold leading-tight text-center").mark("home-welcome-title")
        ui.label("Start here →").classes("text-sm font-medium text-primary")
    _clickable(tile, "Welcome: start here")

    async def greet() -> None:
        session = app.context.session
        if session is None:
            return
        try:
            profile = await io(session.profile)
            name = profile.preferred_username or profile.display_name
        except (NotSignedIn, OrgUnavailable, QueryFailed) as e:
            log.info("welcome: no name to greet: %s", e)
            return
        if name and not title.is_deleted:
            title.set_text(f"Welcome, {name}!")

    ui.timer(0, greet, once=True)
    return True


def welcome_widget() -> None:
    """The Welcome widget: the same celebration and "Getting started", whenever wanted."""
    with (
        ui.element("div")
        .classes("w-full h-full flex flex-col items-center justify-center gap-1")
        .mark("home-welcome-widget") as tile
    ):
        ui.icon("celebration").classes("text-4xl")
        ui.label("Welcome").classes("text-sm text-center leading-tight")
        ui.tooltip("Getting started")
    _clickable(tile, "Welcome: getting started")


def getting_started() -> ui.dialog:
    """The "Getting started" dialog: the steps, ticked by the user, each tick celebrated."""
    fx = juice()
    doc, _ = current_layout()
    done = {step.id for step in STEPS if step.id in doc.welcome_steps}
    with ui.context.client.layout, ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full gap-4 p-6"):
        dialog.mark("home-welcome-dialog")
        with ui.column().classes("gap-1"):
            title = ui.label("Welcome").classes("text-xl font-bold").mark("home-welcome-dialog-title")
            ui.label(
                "A few things to discover on your own: look around for each one and try it, "
                "then come back here and tick it."
            ).classes("opacity-70")
        with ui.column().classes("w-full gap-2"):
            for step in STEPS:
                with (
                    ui.row()
                    .classes("w-full items-center no-wrap gap-2 p-2 rounded-borders")
                    .style("border: 1px solid rgba(127,127,127,0.25)")
                    .mark(f"home-welcome-step-{step.id}") as row
                ):
                    box = ui.checkbox(value=step.id in done).mark(f"home-welcome-check-{step.id}")
                    with ui.column().classes("gap-0"):
                        ui.label(step.label).classes("font-medium")
                        _hint(step)
                box.on_value_change(lambda e, step=step, box=box, row=row: tick(step, e.value, box, row))
        with ui.row().classes("w-full items-center gap-3"):
            progress = ui.label().classes("text-sm opacity-70 grow").mark("home-welcome-progress")
            for link in LINKS:
                ui.button(
                    link.label, icon=link.icon, on_click=lambda link=link: ui.navigate.to(link.url, new_tab=True)
                ).props("flat")
            ui.button("Close", on_click=dialog.close).mark("home-welcome-close")

    def show_progress() -> None:
        progress.set_text(f"{len(done)} of {len(STEPS)} done")

    def tick(step: Step, value: bool, box: ui.checkbox, row: ui.row) -> None:
        doc, _ = current_layout()
        doc = model.set_welcome_step(doc, step.id, value)
        (done.add if value else done.discard)(step.id)
        show_progress()
        finished = value and all_done(doc)
        if finished and doc.show_welcome:
            # The last step: the welcome goes off, and the home page is redrawn (the clock's time).
            save_layout(model.set_welcome(doc, False))
        else:
            save_here(doc)
        if not value:
            return
        fx.bounce(box)
        if finished:
            fx.fireworks(5)
        else:
            fx.hop(row, 0.6)
            fx.burst(box, "sparks")

    async def name_the_org() -> None:
        session = app.context.session
        if session is None:
            return
        try:
            name = (await io(session.org_info)).get("organization", "")
        except (NotSignedIn, OrgUnavailable, QueryFailed) as e:
            log.info("welcome: no org name: %s", e)
            return
        if name and not title.is_deleted:
            title.set_text(f"Welcome to {name}")

    show_progress()
    with dialog:
        ui.timer(0, name_the_org, once=True)
    dialog.on("hide", dialog.delete)
    dialog.open()
    return dialog


def _hint(step: Step) -> None:
    """The step's hint, with its icon where ``{icon}`` is."""
    before, _, after = step.hint.partition("{icon}")
    with ui.row().classes("items-center gap-1 text-xs opacity-70 no-wrap"):
        if before:
            ui.label(before)
        if step.icon and "{icon}" in step.hint:
            ui.icon(step.icon).classes("text-base")
        if after:
            ui.label(after)
