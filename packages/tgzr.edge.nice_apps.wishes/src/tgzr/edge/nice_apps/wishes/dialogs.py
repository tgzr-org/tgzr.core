"""The dialogs: propose or edit a wish, change its status, merge it into another."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.wishes.app import c, create_wishlist, q, similar
from tgzr.edge.nice_apps.wishes.look import status_select
from tgzr.orgs.modules.wishes import contract


def in_page(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run an async handler in the page itself: the button that started it, the dialog it opens
    and what it notifies outlive a redraw of what the button is in."""

    @wraps(fn)
    async def run_there(*args: Any, **kwargs: Any) -> Any:
        with ui.context.client.content:
            return await fn(*args, **kwargs)

    return run_there


async def _ask(
    title: str, marker: str, build: Callable[[], Callable[[], Any]], ok: str, width: str = "w-[36rem]"
) -> str | None:
    """A dialog with an error line: ``build`` draws the fields and returns the blocking call."""
    with ui.dialog() as dialog, ui.card().classes(f"{width} max-w-full gap-2").mark(marker):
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
async def write(
    wish: contract.WishRow | None = None,
    on_similar: Callable[[str], Any] | None = None,
    wishlists: list[contract.Wishlist] | None = None,
    wishlist: str = "",
) -> str | None:
    """Propose a wish in one of ``wishlists`` (``wishlist``: chosen already), or edit ``wish``; its
    id, or None."""
    choices = {w.id: w.title for w in wishlists or []}
    others = await run.io_bound(q, contract.list_wishes, {"limit": 500}) if wish is None else []

    def build() -> Callable[[], Any]:
        into = ui.select(choices, label="Wishlist", value=wishlist if wishlist in choices else None)
        into.classes("w-full").mark("wishes-into").set_visibility(len(choices) > 1)
        if len(choices) == 1:
            into.set_value(next(iter(choices)))
        title = ui.input("Your wish, in a few words", value=wish.title if wish else "")
        title.props(f"autofocus maxlength={contract.MAX_TITLE}").classes("w-full").mark("wishes-title")
        same = ui.column().classes("w-full gap-0").mark("wishes-similar")
        with ui.row().classes("w-full items-center"):
            ui.label("Pitch").classes("text-sm opacity-70")
            ui.space()
            show = ui.toggle({False: "Write", True: "Preview"}, value=False).props("dense flat no-caps")
            show.mark("wishes-preview")
        body = ui.textarea(
            placeholder="Why it matters, how it would work... (markdown)", value=wish.body if wish else ""
        )
        body.props('outlined input-style="min-height: 40vh"').classes("w-full").mark("wishes-body")
        preview = ui.scroll_area().classes("w-full border rounded").style("height: calc(40vh + 24px)")
        with preview:
            shown = ui.markdown().classes("w-full").mark("wishes-body-preview")  # sanitized: NiceGUI's default
        body.bind_visibility_from(show, "value", value=False)
        preview.bind_visibility_from(show, "value", value=True)
        show.on_value_change(lambda e: shown.set_content((body.value or "*Nothing yet.*") if e.value else ""))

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
            if wish:
                return c(contract.edit, payload, wish.id)
            if not into.value:
                raise ValueError("Choose the wishlist.")
            return c(contract.propose, {**payload, "wishlist": into.value})

        return call

    title, ok = ("Edit the wish", "Save") if wish else ("Make a wish", "Propose")
    return await _ask(title, "wishes-write", build, ok, width="w-[48rem]")


@in_page
async def change_status(
    wish: contract.WishRow, statuses: list[contract.WishStatus], to: str | None = None
) -> str | None:
    """Its status, among its wishlist's, and the reason; ``to``: the one chosen already."""

    def build() -> Callable[[], Any]:
        status = status_select(statuses, to or wish.status, label="Status").classes("w-full")
        status.mark("wishes-status")
        reason = ui.textarea("Why (its author and supporters read it)", value="" if to else wish.reason)
        reason.props("autogrow autofocus")
        reason.classes("w-full").mark("wishes-reason")
        return lambda: c(contract.set_status, {"status": status.value, "reason": reason.value or ""}, wish.id)

    return await _ask(wish.title, "wishes-moderate", build, "Save")


@in_page
async def merge(wish: contract.WishRow) -> str | None:
    """``wish`` is a duplicate; the id of the wish that is kept, or None."""
    others = await run.io_bound(q, contract.list_wishes, {"wishlist": wish.wishlist, "limit": 500})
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


@in_page
async def new_wishlist(groups: list[contract.WishlistGroup]) -> str | None:
    """Its entity id, or None. ``groups``: where the user may create it; none: with the first group."""
    by_id = {g.id: g for g in groups}

    def build() -> Callable[[], Any]:
        name = ui.input("Its name", value="Wishes").props("autofocus").classes("w-full").mark("wishes-create-name")
        into = ui.select({g.id: g.title for g in groups}, label="In", value=groups[0].id if len(groups) == 1 else None)
        into.classes("w-full").mark("wishes-create-group").set_visibility(len(groups) > 1)
        everyone = ui.checkbox("Every member can make wishes in it and discuss them", value=True)
        everyone.mark("wishes-create-everyone")

        def can_share() -> bool:
            """Giving access takes more than creating: the first group is the user's own to share."""
            return not groups or (into.value in by_id and by_id[into.value].can_share)

        everyone.bind_visibility_from(into, "value", backward=lambda _v: can_share())
        ui.label(
            "Those who can write in the group of wishlists can too. The editors of a wishlist moderate it, and "
            "its statuses and the least trust of an upvote are among its settings."
        ).classes("text-sm opacity-70")

        def call() -> str:
            if groups and not into.value:
                raise ValueError("Choose where to create it.")
            return create_wishlist(name.value or "", can_share() and bool(everyone.value), into.value)

        return call

    return await _ask("New wishlist", "wishes-create-dialog", build, "Create")
