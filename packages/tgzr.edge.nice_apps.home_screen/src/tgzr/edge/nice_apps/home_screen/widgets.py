"""The home screen's own widgets: an app shortcut (``widget:home_screen:app``),
a clock (showing the welcome until "Getting started" is done), the Welcome
widget, a help button, a link to the home screen's preferences, and the
context (client API 3): the picked entity with quick actions."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from nicegui import ui
from pydantic import BaseModel, Field
from tgzr.edge.nice_apps.home_screen.app import app, current_layout
from tgzr.edge.nice_apps.home_screen.help import help_dialog
from tgzr.edge.nice_apps.home_screen.welcome import welcome_tile, welcome_widget
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.libs.nice.controls.pydantic_ui import ColorField

TILE = "no-underline text-inherit w-full h-full flex flex-col items-center justify-center gap-1"


class AppShortcut(BaseModel):
    app: str = Field(default="", description="The app to open (its name)")
    color: Annotated[str, ColorField.Options()] = Field(
        default="", description="The icon's color (CSS); empty: the theme's"
    )


@app.widget(
    "app",
    title="App shortcut",
    icon="apps",
    description="Opens an app.",
    options=AppShortcut,
    item=NiceApp,  # Add to Home Screen on an app, where another app lists them
    offered_in=["apps_drawer.app_menu"],
    options_for=lambda target: AppShortcut(app=target.name),
)
def app_shortcut(options: AppShortcut) -> None:
    try:
        target = app.context.manager.get_app(options.app)
    except LookupError:
        with (
            ui.column()
            .classes("w-full h-full items-center justify-center gap-1 opacity-60")
            .mark(f"home-shortcut-missing-{options.app}")
        ):
            ui.icon("help_outline").classes("text-3xl")
            ui.label(f"{options.app or 'no app'}: not installed").classes("text-xs text-center")
        return
    with ui.link(target=target.url()).classes(TILE).mark(f"home-shortcut-{target.name}"):
        icon = ui.icon(target.icon).classes("text-4xl")
        if options.color:
            icon.style(f"color: {options.color}")
        ui.label(target.title).classes("text-sm text-center leading-tight")
        if current_layout()[0].shortcut_tooltips:  # a home screen preference
            ui.tooltip(target.description or target.title)


class ClockOptions(BaseModel):
    seconds: bool = Field(default=True, description="Show the seconds")
    date: bool = Field(default=True, description="Show the date under the time")


@app.widget(
    "clock",
    title="Clock",
    icon="schedule",
    description="The time, and the date if you want.",
    size=(2, 1),
    options=ClockOptions,
)
def clock(options: ClockOptions) -> None:
    """The time; the welcome instead while the user's layout shows it (:mod:`.welcome`)."""
    if not welcome_tile():
        clock_face(options)


def clock_face(options: ClockOptions) -> None:
    """Fits its text to the tile: the root is a CSS size container and the font
    size is in container units, so the browser resizes it with no round trip
    (the min-height keeps it visible where the parent gives no height)."""
    root = ui.element("div").classes("w-full h-full min-h-[2.5rem] flex flex-col items-center justify-center")
    root.style("container-type: size;")
    width = 20 if options.seconds else 30  # cqw: HH:MM:SS is wider than HH:MM
    height = 45 if options.date else 70
    with root:
        time = (
            ui.label()
            .style(
                f"font-size: max(min({width}cqw, {height}cqh), min({width}cqw, 1.5rem)); line-height: 1; "
                "white-space: nowrap; font-variant-numeric: tabular-nums;"
            )
            .mark("home-clock")
        )
        day = (
            ui.label()
            .style(
                "font-size: max(min(9cqw, 20cqh), min(9cqw, .75rem)); line-height: 1.2; "
                "white-space: nowrap; opacity: .7;"
            )
            .mark("home-clock-date")
        )
        day.set_visibility(options.date)

    def tick() -> None:
        now = datetime.now()
        time.set_text(now.strftime("%H:%M:%S" if options.seconds else "%H:%M"))
        day.set_text(now.strftime("%a %d %b"))

    tick()
    ui.timer(1.0, tick)


@app.widget(
    "welcome",
    title="Welcome",
    icon="celebration",
    description="A celebration, and the first steps to take.",
)
def welcome() -> None:
    welcome_widget()


@app.widget("help", title="Help", icon="help_outline", description="How to use the home screen.")
def help_button() -> None:
    with ui.element("div").classes(TILE + " cursor-pointer").on("click", help_dialog).mark("home-help"):
        ui.icon("help_outline").classes("text-4xl")
        ui.label("Help").classes("text-sm text-center leading-tight")
        ui.tooltip("How to use the home screen")


@app.widget(
    "preferences", title="Home screen preferences", icon="settings", description="Opens the home screen's preferences."
)
def preferences_shortcut() -> None:
    with ui.link(target=app.url("/preferences")).classes(TILE).mark("home-preferences-shortcut"):
        ui.icon("settings").classes("text-4xl")
        ui.label("Preferences").classes("text-sm text-center leading-tight")
        ui.tooltip("Home screen preferences")


@app.widget(
    "context",
    title="Context",
    icon="account_tree",
    size=(2, 1),
    description="The context you picked, with quick actions.",
)
def context_widget() -> None:
    """``app.context.entity``: change it, or open its environments and access."""
    with ui.column().classes("w-full h-full justify-center gap-1 p-2").mark("home-context"):
        label = ui.label("").classes("text-sm font-medium truncate").mark("home-context-label")
        with ui.row().classes("gap-1"):
            ui.button(icon="account_tree", on_click=lambda: ui.navigate.to("/apps/manage/context")).props(
                "flat dense round size=sm"
            ).tooltip("Pick a context").mark("home-context-pick")
            env = (
                ui.button(icon="inventory_2", on_click=lambda: ui.navigate.to("/apps/manage/environments"))
                .props("flat dense round size=sm")
                .tooltip("Environments")
                .mark("home-context-envs")
            )
            acc = (
                ui.button(icon="lock", on_click=lambda: ui.navigate.to("/apps/manage/access"))
                .props("flat dense round size=sm")
                .tooltip("Access")
                .mark("home-context-access")
            )
    seen = {"revision": -1}

    def show() -> None:
        state = app.context.runtime.context
        seen["revision"] = state.revision
        entity = state.entity
        label.set_text(f"{entity.type}: {entity.label}" if entity else "No context")
        env.set_enabled(entity is not None)
        acc.set_enabled(entity is not None)

    show()
    ui.timer(1.0, lambda: show() if app.context.runtime.context.revision != seen["revision"] else None)
