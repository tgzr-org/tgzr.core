"""The ``NiceApp``, its settings document and the state its pages follow."""

from __future__ import annotations

import logging
from typing import Any

from tgzr.edge.nice_apps.basic_entity_browser.model import Settings
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout
from tgzr.edge.nice_client.user_documents import DocumentInvalid

log = logging.getLogger("tgzr.edge.nice_apps.basic_entity_browser")

app = NiceApp(
    "basic_entity_browser",
    title="Entity Browser",
    description="Browse the org's entities in columns, search them, and see their details.",
    icon="view_column",
    client_api=">=3,<4",  # 3: the context (Use as context), OrgSession
    # The columns need the width: the left drawer starts hidden (its toggle stays).
    layout=ShellLayout(left_drawer=Panel(open=False)),
)

# The display options: the top bar and the Settings page edit the same document,
# kept for the user and synced by the org to their other machines.
settings = app.document("settings", Settings)


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.revision = 0  # counts the settings' changes: open pages follow it

    def changed(self) -> None:
        self.revision += 1


state = State()


def current_settings() -> Settings:
    """The user's settings; the defaults when the stored document cannot be used."""
    try:
        return settings.load()
    except DocumentInvalid as e:
        log.warning("entity browser: using the default settings: %s", e)
        return Settings()


def save_settings(**changes: Any) -> Settings:
    """Change some settings (the top bar's options) and save them."""
    value = Settings.model_validate(current_settings().model_dump() | changes)
    settings.save(value)
    state.changed()
    return value


@settings.on_change
def settings_changed_elsewhere(value: Settings) -> None:
    """Another machine of the user changed (or deleted) the settings."""
    state.changed()
