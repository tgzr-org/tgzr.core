"""The Preferences page (``/apps/processes/preferences``, a user document): Wrap lines."""

from __future__ import annotations

from typing import Any

from nicegui import ui

from .app import app, current_prefs, prefs


@app.page("/preferences", title="Preferences")
def preferences_page() -> None:
    ui.label("Preferences").classes("text-2xl")
    ui.label("Kept for you in this org: saved on this machine, then synced to your other ones.").classes("opacity-70")

    def wrap(e: Any) -> None:
        prefs.save(current_prefs().model_copy(update={"wrap_lines": bool(e.value)}))

    ui.switch("Wrap lines", value=current_prefs().wrap_lines, on_change=wrap).mark("proc-wrap")
    ui.label("Long lines of a run's output wrap instead of scrolling sideways.").classes("text-sm opacity-70")
