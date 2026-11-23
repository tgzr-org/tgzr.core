"""Example app for tgzr.edge.nice_client: uses the MOTD service.

It requires ``tgzr.edge.nice_apps.example_motd`` (the contract) and declares
``app.require(MotdService)``: the client refuses this app when no installed
app provides the service, and sets the provider up first. It does not care
which implementation it gets: the base app's, or one replacing it (such as
``tgzr.edge.nice_apps.example_motd_emoji``).

Its only feature is a widget, ``widget:example_motd_widget:motd``: a tile
that shows the message of the day in a dialog when clicked (put it on the
home screen).

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    example_motd_widget = "tgzr.edge.nice_apps.example_motd_widget:MotdWidgetPlugin"
"""

from __future__ import annotations

from nicegui import ui
from tgzr.edge.nice_apps.example_motd.service import MotdService
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin
from tgzr.edge.nice_client.services import ServiceError

try:
    from tgzr.edge.nice_apps.example_motd_widget._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["MotdWidgetPlugin", "app", "motd"]

app = NiceApp(
    "example_motd_widget",
    title="Message of the day widget",
    description="A widget showing the message of the day.",
    icon="campaign",
    client_api=">=3,<4",  # services (D65): unchanged in client API 3
)
motd = app.require(MotdService)  # typed: motd.get() is a MotdService


def current_message() -> str:
    """The message of the day from the bound implementation; never raises:
    the client refuses this app when the service cannot be given, so an error
    here is unexpected and shown as such."""
    try:
        return motd.get().message()
    except ServiceError as e:
        return f"No message of the day: {e}"


@app.widget(
    "motd",
    title="Message of the day",
    icon="campaign",
    description="Shows the message of the day when clicked.",
    size=(1, 1),
)
def motd_widget() -> None:
    """A clickable tile; the dialog is built inside the widget's root, so it
    lives as long as the tile does."""
    root = (
        ui.element("div")
        .classes("w-full h-full min-h-[2.5rem] flex flex-col items-center justify-center cursor-pointer gap-1")
        .style("container-type: size;")
        .mark("motd-tile")
    )
    with root:
        ui.icon("campaign").style("font-size: max(min(40cqw, 50cqh), 1.5rem);")
        ui.label("MOTD").classes("opacity-70").style("font-size: max(min(14cqw, 18cqh), 0.75rem); line-height: 1;")
        with ui.dialog() as dialog, ui.card().classes("items-center"):
            ui.label("Message of the day").classes("text-lg")
            text = ui.label().classes("text-xl text-center").mark("motd-message")
            ui.button("Close", on_click=dialog.close).props("flat")

    def show() -> None:
        text.set_text(current_message())
        dialog.open()

    root.on("click", show)


class MotdWidgetPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
