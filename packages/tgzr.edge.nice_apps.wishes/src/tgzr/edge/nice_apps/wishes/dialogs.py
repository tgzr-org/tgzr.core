"""The dialogs: propose or edit a wish, change its status, merge it into another."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.wishes.app import c, q, similar
from tgzr.orgs.modules.wishes import contract


def in_page(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run an async handler in the page itself: the button that started it, the dialog it opens
    and what it notifies outlive a redraw of what the button is in."""

    @wraps(fn)
    async def run_there(*args: Any, **kwargs: Any) -> Any:
        with ui.context.client.content:
            return await fn(*args, **kwargs)

    return run_there


async def _ask(title: str, marker: str, build: Callable[[], Callable[[], Any]], ok: str) -> str | None:
    """A dialog with an error line: ``build`` draws the fields and returns the blocking call."""
    with ui.dialog() as dialog, ui.card().classes("w-[36rem] max-w-full gap-2").mark(marker):
        ui.label(title).classes("text-h6")
        call = build()
        error = ui.label().classes("text-negative text-sm").mark(f"{marker}-error")

        async def go() -> None:
            send.disable()
            try:
                done = await run.io_bound(call)
            except Exception as e:  # noqa: BLE001 - said in the dialog
                error.set_text(str(e))
                send.enable()
                return
            dialog.submit(done)

        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            send = ui.button(ok, on_click=go).mark(f"{marker}-send")
    done = await dialog
    if not dialog.is_deleted:
        dialog.delete()
    return done


@in_page
async def write(wish: contract.WishRow | None = None, on_similar: Callable[[str], Any] | None = None) -> str | None:
    """Propose a wish, or edit ``wish``; its id, or None."""
    others = await run.io_bound(q, contract.list_wishes, {"limit": 500}) if wish is None else []

    def build() -> Callable[[], Any]:
        title = ui.input("Your wish, in a few words", value=wish.title if wish else "")
        title.props(f"autofocus maxlength={contract.MAX_TITLE}").classes("w-full").mark("wishes-title")
        same = ui.column().classes("w-full gap-0").mark("wishes-similar")
        body = ui.textarea("Tell more (markdown)", value=wish.body if wish else "").props("autogrow")
        body.classes("w-full").mark("wishes-body")

        def look() -> None:
            same.clear()
            found = similar(title.value or "", others)
            if not found:
                return
            with same:
                ui.label("Is it one of these?").classes("text-sm opacity-70")
                for w in found:
                    ui.button(w.title, on_click=lambda _e, i=w.id: on_similar(i) if on_similar else None).props(
                        "flat dense no-caps align=left"
                    ).mark(f"wishes-similar-{w.id}")

        title.on_value_change(lambda _e: look())

        def call() -> str:
            payload = {"title": title.value or "", "body": body.value or ""}
            return c(contract.edit, payload, wish.id) if wish else c(contract.propose, payload)

        return call

    return await _ask("Edit the wish" if wish else "Make a wish", "wishes-write", build, "Save" if wish else "Propose")


@in_page
async def change_status(wish: contract.WishRow) -> str | None:
    def build() -> Callable[[], Any]:
        status = ui.select(contract.STATUSES, label="Status", value=wish.status).classes("w-full").mark("wishes-status")
        reason = ui.textarea("Why (its author and supporters read it)", value=wish.reason).props("autogrow")
        reason.classes("w-full").mark("wishes-reason")
        return lambda: c(contract.set_status, {"status": status.value, "reason": reason.value or ""}, wish.id)

    return await _ask(wish.title, "wishes-moderate", build, "Save")


@in_page
async def merge(wish: contract.WishRow) -> str | None:
    """``wish`` is a duplicate; the id of the wish that is kept, or None."""
    others = await run.io_bound(q, contract.list_wishes, {"limit": 500})
    choices = {w.id: w.title for w in others if w.id != wish.id}

    def build() -> Callable[[], Any]:
        ui.label(f"“{wish.title}” leaves the list, and its votes count for the wish you choose. This cannot be undone.")
        kept = ui.select(choices, label="The wish to keep", with_input=True).classes("w-full").mark("wishes-kept")

        def call() -> str:
            if not kept.value:
                raise ValueError("Choose the wish to keep.")
            c(contract.merge, {"into": kept.value}, wish.id)
            return kept.value

        return call

    return await _ask("Merge a duplicate", "wishes-merge", build, "Merge")
