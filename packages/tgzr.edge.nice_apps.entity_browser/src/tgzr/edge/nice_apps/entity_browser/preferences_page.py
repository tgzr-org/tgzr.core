"""The Preferences page: the display options, a user document."""

from __future__ import annotations

from nicegui import ui
from tgzr.edge.nice_apps.entity_browser.app import app, preferences, state
from tgzr.edge.nice_apps.entity_browser.model import Preferences
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm


@app.page("/preferences", title="Preferences")
def preferences_page() -> None:
    ui.label("Preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")
    seen = state.revision

    def changed(message: str) -> None:
        nonlocal seen
        state.changed()
        seen = state.revision
        ui.notify(message, type="positive")
        form.refresh()

    def save(value: Preferences) -> None:
        preferences.save(value)
        changed("Preferences saved")

    def revert() -> None:
        preferences.delete()
        changed("Back to the default preferences")

    @ui.refreshable
    def form() -> None:
        try:
            value, own = preferences.load(), preferences.exists()
        except DocumentInvalid as e:  # e.g. saved by another version of the app: Revert is the way out
            ui.label(f"The stored preferences cannot be used: {e}").classes("text-negative").mark(
                "eb-preferences-invalid"
            )
            value, own = None, True
        if value is not None:
            ui.label("Your own preferences." if own else "The default preferences.").classes("opacity-70").mark(
                "eb-preferences-state"
            )
            PydanticForm(value, on_submit=save).mark("eb-preferences-form")
        ui.button("Revert to default", icon="restart_alt", on_click=revert).props("flat").mark(
            "eb-preferences-revert"
        ).set_enabled(own)

    def follow() -> None:  # changed from the Browse page's top bar, or another machine
        nonlocal seen
        if state.revision != seen:
            seen = state.revision
            form.refresh()

    form()
    ui.timer(1.0, follow)
