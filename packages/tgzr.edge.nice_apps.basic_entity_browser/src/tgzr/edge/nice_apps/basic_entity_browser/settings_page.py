"""The Settings page: the display options, a user document."""

from __future__ import annotations

from nicegui import ui
from tgzr.edge.nice_apps.basic_entity_browser.app import app, settings, state
from tgzr.edge.nice_apps.basic_entity_browser.model import Settings
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm


@app.page("/settings", title="Settings")
def settings_page() -> None:
    ui.label("Settings").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")
    seen = state.revision

    def changed(message: str) -> None:
        nonlocal seen
        state.changed()
        seen = state.revision
        ui.notify(message, type="positive")
        form.refresh()

    def save(value: Settings) -> None:
        settings.save(value)
        changed("Settings saved")

    def revert() -> None:
        settings.delete()
        changed("Back to the default settings")

    @ui.refreshable
    def form() -> None:
        try:
            value, own = settings.load(), settings.exists()
        except DocumentInvalid as e:  # e.g. saved by another version of the app: Revert is the way out
            ui.label(f"The stored settings cannot be used: {e}").classes("text-negative").mark("beb-settings-invalid")
            value, own = None, True
        if value is not None:
            ui.label("Your own settings." if own else "The default settings.").classes("opacity-70").mark(
                "beb-settings-state"
            )
            PydanticForm(value, on_submit=save).mark("beb-settings-form")
        ui.button("Revert to default", icon="restart_alt", on_click=revert).props("flat").mark(
            "beb-settings-revert"
        ).set_enabled(own)

    def follow() -> None:  # changed from the Browse page's top bar, or another machine
        nonlocal seen
        if state.revision != seen:
            seen = state.revision
            form.refresh()

    form()
    ui.timer(1.0, follow)
