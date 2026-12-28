"""The dialogs that use points: boosting someone, and paying another app (trust, for a wish)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.points.app import PointsError, in_words, points_org, refresh, session, state
from tgzr.edge.nice_apps.points.colors import fill
from tgzr.edge.nice_apps.points.look import AmountSlider, balance, celebrate, giver_of, in_page, number
from tgzr.edge.nice_client.mentions import org_resolve, org_suggest
from tgzr.libs.nice.controls.mentions import MentionPicker
from tgzr.libs.nice.tools.juice import juice
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.modules.points import contract as points
from tgzr.orgs.modules.points_client import contract as client

log = logging.getLogger("tgzr.edge.nice_apps.points")

CELEBRATE = 0.5  # seconds the dialog stays for its button to be seen


def give(kind: str, amount: int, member: str) -> None:
    """Blocking. ``member``: a member id of this org."""
    org, _status = points_org()
    actor = session().query(client.people, {"members": [member]}).get(member)
    if actor is None:
        raise PointsError("They have not signed in to this org yet: they cannot receive anything.")
    org.command(points.give, {"kind": kind, "amount": amount, "to": actor})


def sending(dialog: ui.dialog, send: ui.button, cancel: ui.button, on: bool) -> None:
    """While the points leave, the dialog stays: closing it would lose what came of them."""
    dialog.props("persistent") if on else dialog.props(remove="persistent")
    cancel.set_enabled(not on)
    send.set_enabled(not on)
    if on:
        juice().squash(send)


async def sent(send: ui.button, kind: points.KindInfo, amount: int) -> None:
    """The points left: the button says so and celebrates, and the dialog waits for it."""
    send.set_text(f"{kind.past}!")
    send.set_icon("check")
    send.classes("pointer-events-none").enable()  # not dimmed, and not clicked again
    celebrate(send, kind.name, amount)
    await asyncio.sleep(CELEBRATE)


def cannot(otherwise: str) -> None:
    """Say why there is no wallet to take points from."""
    how = " Open Boost & Trust to connect." if state.connect else ""
    ui.notify((state.error or otherwise) + how, type="warning")


@in_page
async def give_dialog(member: str = "", kind: str = "") -> None:
    """``member``: chosen already (a member id of this org)."""
    await run.io_bound(refresh)
    given = state.kinds.get(kind) or next((k for k in state.kinds.values() if k.gives), None)
    if state.wallet is None or given is None:
        cannot("There is nothing to give in your points org.")
        return
    has = balance(given.name).amount
    if not has:
        ui.notify(f"You have no {given.title.lower()} left for now.", type="warning")
        return
    got = state.kinds.get(given.gives or "", given)
    s = session()
    chosen = await org_resolve(s, [f"member:{member}"]) if member else []
    with ui.dialog() as dialog, ui.card().classes("w-[26rem] max-w-full gap-2").mark("points-give-dialog"):
        ui.label(f"{given.verb} someone").classes("text-h6")
        to = MentionPicker(org_suggest(s), kinds={"member"}, label="Who", value=chosen, multiple=False)
        to.classes("w-full").mark("points-give-to")

        def check() -> None:
            n = amount.value // given.per
            hint.set_text(
                f"{given.per} {given.title.lower()} make 1 {got.title.lower()}: about {number(n)} for them. "
                f"You have {number(has)} {given.title.lower()}."
            )
            send.set_enabled(bool(to.picked) and amount.valid)

        start = min(has, max(10, given.per))
        amount = AmountSlider("points-give-amount", kind=given.name, least=1, most=has, value=start, on_change=check)
        hint = ui.label().classes("text-sm opacity-70 text-center w-full")
        error = ui.label().classes("text-negative text-sm").mark("points-give-error")

        async def go() -> None:
            sending(dialog, send, cancel, True)
            n = amount.value
            try:
                await run.io_bound(give, given.name, n, to.picked[0].id.removeprefix("member:"))
            except Exception as e:  # noqa: BLE001 - said in the dialog
                error.set_text(in_words(e))
                sending(dialog, send, cancel, False)
                check()
                return
            await sent(send, given, n)
            dialog.submit((to.picked[0].label, n))

        with ui.row().classes("w-full justify-end items-center"):
            cancel = ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            send = ui.button(given.verb, icon=given.icon or None, on_click=go).props("size=lg").mark("points-give-send")
            fill(send, given.name)
        to.on_value_change(lambda _e: check())
        check()
    done = await dialog
    if not dialog.is_deleted:
        dialog.delete()
    if done:
        who, n = done
        ui.notify(f"{given.past} {who} with {number(n)}. Thank you!", type="positive")
        await run.io_bound(refresh)


@in_page
async def pay_dialog(
    kind: str,
    *,
    app: str,
    what: str,
    minimum: int,
    prepare: Callable[[int], str],
    cancel: Callable[[str], None] | None,
) -> Any:
    from tgzr.edge.nice_apps.points.service import Paid

    await run.io_bound(refresh)
    spent = state.kinds.get(kind)
    if state.wallet is None or spent is None:
        cannot(f"Your points org has no {kind}.")
        return None
    title, has = spent.title.lower(), balance(kind).amount
    asked: dict[str, str] = {}  # the reference of a payment whose end is not known yet

    def pay(amount: int) -> Paid:
        org, status = points_org()
        if "reference" not in asked:
            asked["reference"] = prepare(amount)
        reference = asked["reference"]
        try:
            org.command(
                points.spend,
                {"kind": kind, "amount": amount, "org": status.org_url, "app": app, "reference": reference},
            )
        except ProblemError as e:
            if 400 <= e.status < 500:  # refused for sure: nothing was spent
                asked.clear()
                if cancel is not None:
                    try:
                        cancel(reference)
                    except Exception as undo:  # noqa: BLE001 - the refusal is what to say
                        log.info("points: %s not cancelled: %s", reference, undo)
            raise
        try:
            token = org.query(points.receipt, {"org": status.org_url, "reference": reference}).token
        except Exception:  # noqa: BLE001 - paid: the app asks for the receipt again
            token = None
        return Paid(reference, amount, token)

    with ui.dialog() as dialog, ui.card().classes("w-[26rem] max-w-full gap-2").mark("points-pay-dialog"):
        ui.label(what).classes("text-h6")
        if has < minimum:
            ui.label(f"This takes at least {number(minimum)} {title}, and you have {number(has)}.").mark(
                "points-pay-short"
            )
            if giver := giver_of(kind):
                ui.label(f"You get {title} when people {giver.verb.lower()} you.").classes("text-sm opacity-70")
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=lambda: dialog.submit(None)).props("flat")
        else:

            def check() -> None:
                send.set_enabled(amount.valid)

            amount = AmountSlider(
                "points-pay-amount", kind=kind, least=minimum, most=has, value=minimum, on_change=check
            )
            ui.label(f"You have {number(has)} {title}. What you spend does not come back.").classes(
                "text-sm opacity-70 text-center w-full"
            )
            error = ui.label().classes("text-negative text-sm").mark("points-pay-error")

            async def go() -> None:
                sending(dialog, send, cancel_button, True)
                try:
                    paid = await run.io_bound(pay, amount.value)
                except Exception as e:  # noqa: BLE001 - said in the dialog
                    error.set_text(str(e) if not asked else f"{in_words(e)} Try again: you will not pay twice.")
                    amount.set_enabled(not asked)
                    sending(dialog, send, cancel_button, False)
                    check()
                    return
                await sent(send, spent, paid.amount)
                dialog.submit(paid)

            with ui.row().classes("w-full justify-end items-center"):
                cancel_button = ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                send = fill(ui.button(spent.verb, icon=spent.icon or None, on_click=go).props("size=lg"), kind)
                send.mark("points-pay-send")
            check()
    paid = await dialog
    if not dialog.is_deleted:
        dialog.delete()
    if paid is not None:
        await run.io_bound(refresh)
    return paid
