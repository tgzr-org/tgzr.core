"""The ``NiceApp``, its settings, and the state its pages, widget and panel follow.

The unread counts come from the org (``messages.unread_counts``) at connect and again whenever
the org says a delivery changed (``@app.on_org_events``, V3-D45): no polling of the org.
"""

from __future__ import annotations

import logging
from typing import Any

from nicegui import run
from tgzr.edge.nice_apps.messages.model import Settings
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.context import EntityRef
from tgzr.edge.nice_client.host import Host
from tgzr.edge.nice_client.user_documents import DocumentInvalid
from tgzr.orgs.modules.messages import contract

log = logging.getLogger("tgzr.edge.nice_apps.messages")

app = NiceApp(
    "messages",
    title="Messages",
    description="Your messages: inbox, outbox, an unread count and a mini inbox.",
    icon="mail",
    client_api=">=3.2,<4",  # 3: org events (V3-D45), mentions; 3.2: action contexts
)
# Where other packages' actions show (V3-D58): part of this app's API.
entity_context = app.action_context(
    "entity",
    kind="menu",
    item=EntityRef,
    title="Message's entity",
    description="The entity a message is about (a dropdown in the message's view)",
)
settings = app.document("settings", Settings)
host = app.require(Host)


class State:
    """Process-wide state (one client process serves one user)."""

    def __init__(self) -> None:
        self.version = 0  # moves on every change (counts, a message filed...): pages follow it
        self.counts = contract.UnreadCounts(total=0, by_category={})
        self.error = ""

    def changed(self) -> None:
        self.version += 1


state = State()


def current_settings() -> Settings:
    try:
        return settings.load()
    except DocumentInvalid as e:
        log.warning("messages: using the default settings: %s", e)
        return Settings()


def save_settings(**changes: Any) -> Settings:
    value = Settings.model_validate(current_settings().model_dump(by_alias=True) | changes)
    settings.save(value)
    state.changed()
    return value


@settings.on_change
def _settings_changed(_value: Settings) -> None:
    state.changed()


def session() -> Any:
    return app.context.session


def unread(category: str | None = None) -> int:
    """The unread count, of one category ("" : none) or all (None)."""
    if category is None:
        return state.counts.total
    return state.counts.by_category.get(category, 0)


def refresh_counts() -> None:
    """Blocking: ask the org for the unread counts."""
    s = session()
    if s is None:
        return
    try:
        state.counts = s.q(contract.unread_counts, {})
        state.error = ""
    except Exception as e:  # noqa: BLE001 - shown by the widget; the next event tries again
        state.error = str(e)
    state.changed()


@app.connect
async def _connected() -> None:
    await run.io_bound(refresh_counts)


@app.on_org_events("messages.Delivery", debounce=0.3)
async def _deliveries(events: list[Any]) -> None:
    """A delivery changed (a new message, one read or filed on another machine): new counts,
    and a desktop notification for new messages."""
    await run.io_bound(refresh_counts)
    arrived = [e for e in events if e.event_type == "messages.Delivery.Delivered"]
    if arrived and current_settings().notify:
        try:
            title = "A new message" if len(arrived) == 1 else f"{len(arrived)} new messages"
            host.get().notify(title, f"{state.counts.total} unread")
        except Exception as e:  # noqa: BLE001 - no window to notify: the badge still shows
            log.info("messages: no notification: %s", e)
