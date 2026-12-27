"""The attention item in the header, on every page: what needs the user's attention in this org
(``org.attention``, the number on the org's badge), and each app's part in a menu, with what it is
about when its module says so; a part opens its app, on the page that shows it.

The org says nothing when the count changes: it is read when a window connects, when the menu
opens, and every :data:`EVERY` seconds while a window is open (one query for all windows).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.home_screen.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.orgs.contract.builtins import org as org_contract

log = logging.getLogger("tgzr.edge.nice_apps.home_screen")

EVERY = 20.0  # seconds between two reads while a window is open


@dataclass
class Attention:
    """Process-wide (one client process serves one user)."""

    count: int | None = None  # None: not read yet, or the org counts nothing
    by_module: dict[str, int] = field(default_factory=dict)
    details: dict[str, org_contract.Attention] = field(default_factory=dict)
    version: int = 0
    read_at: float = 0.0

    def changed(self) -> None:
        self.version += 1


attention = Attention()


def refresh(force: bool = False) -> None:
    """Blocking: read ``org.attention`` (at most every few seconds unless ``force``)."""
    session = app.context.session if app.context is not None else None
    now = time.monotonic()
    if session is None or (not force and now - attention.read_at < EVERY * 0.75):
        return
    attention.read_at = now
    try:
        answer = session.q(org_contract.attention, {})
    except Exception as e:  # noqa: BLE001 - offline, signed out: keep the last count
        log.debug("home screen: attention not read: %s", e)
        return
    if (answer.count, answer.by_module, answer.details) != (
        attention.count,
        attention.by_module,
        attention.details,
    ):
        attention.count, attention.by_module = answer.count, dict(answer.by_module)
        attention.details = dict(answer.details)
        attention.changed()


def _apps() -> dict[str, NiceApp]:
    """The apps with a page, by name (a module's part opens the app of its name)."""
    manager = app.context.manager if app.context is not None else None
    return {a.name: a for a in manager.with_main_page()} if manager is not None else {}


@app.connect
async def _connected() -> None:
    await run.io_bound(refresh, True)


@app.header
def attention_item(shown: NiceApp, path: str) -> None:
    """A bell with the count; the menu lists each app's part."""

    @ui.refreshable
    def details() -> None:
        apps = _apps()
        parts = sorted(attention.by_module.items(), key=lambda kv: (-kv[1], kv[0]))
        if not any(count for _ns, count in parts):
            ui.label("Nothing needs your attention.").classes("p-3 opacity-70").mark("attention-menu-none")
            return
        for ns, count in parts:
            if not count:
                continue
            target = apps.get(ns)
            title = target.title if target is not None else ns
            detail = attention.details.get(ns)
            url = target.url(detail.page if detail and detail.page else "/") if target is not None else ""
            item = ui.menu_item(on_click=(lambda _e=None, u=url: ui.navigate.to(u)) if url else None).mark(
                f"attention-menu-{ns}"
            )
            with item, ui.row().classes("w-full items-center gap-3 no-wrap"):
                ui.badge(str(count), color="negative")
                with ui.column().classes("gap-0"):
                    ui.label(title)
                    if detail is not None and detail.text:
                        ui.label(detail.text).classes("text-xs opacity-70").mark(f"attention-text-{ns}")
                if target is not None:
                    ui.icon(target.icon or "apps").classes("opacity-60 ml-auto")

    async def opened() -> None:
        await run.io_bound(refresh, True)
        details.refresh()

    with ui.button(icon="notifications").props("flat round dense color=white").mark("attention-item"):
        ui.badge(color="negative").props("floating").mark("attention-count").bind_text_from(
            attention, "version", backward=lambda _v: str(attention.count or "")
        ).bind_visibility_from(attention, "version", backward=lambda _v: bool(attention.count))
        with ui.menu().on("before-show", opened):
            details()

    seen = {"version": attention.version}

    async def follow() -> None:
        await run.io_bound(refresh)
        if attention.version != seen["version"]:
            seen["version"] = attention.version
            details.refresh()

    ui.timer(EVERY, follow)


def counts() -> dict[str, Any]:
    """The last count read (for tests and other apps)."""
    return {"count": attention.count, "by_module": dict(attention.by_module)}
