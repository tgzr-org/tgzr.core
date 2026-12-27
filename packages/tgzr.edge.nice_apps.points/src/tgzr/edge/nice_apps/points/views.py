"""The Boost & Trust page, its dialogs (give, pay) and the balance widget."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from inspect import isawaitable
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.points.app import (
    PointsError,
    app,
    claim,
    current_preferences,
    in_words,
    points_org,
    preferences,
    refresh,
    session,
    state,
)
from tgzr.edge.nice_apps.points.service import Paid
from tgzr.edge.nice_client.mentions import org_resolve, org_suggest
from tgzr.libs.nice.controls.mentions import MentionPicker
from tgzr.orgs.contract import ProblemError
from tgzr.orgs.modules.points import contract as points
from tgzr.orgs.modules.points_client import contract as client

log = logging.getLogger("tgzr.edge.nice_apps.points")

NEEDS = ["points_client"]


def number(n: int) -> str:
    return f"{n:,}".replace(",", " ")  # a narrow space: 1 250


def when(t: datetime) -> str:
    local, now = t.astimezone(), datetime.now().astimezone()
    if local.date() == now.date():
        return local.strftime("%H:%M")
    return local.strftime("%b %d" if local.year == now.year else "%Y-%m-%d")


def balance(kind: str) -> points.Balance:
    held = state.wallet.balances.get(kind) if state.wallet else None
    return held or points.Balance(kind=kind, amount=0, earned=0)


def in_page(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run an async handler in the page itself: the button that started it, the dialog it opens
    and what it notifies outlive a redraw of what the button is in."""

    @wraps(fn)
    async def run_there(*args: Any, **kwargs: Any) -> Any:
        with ui.context.client.content:
            return await fn(*args, **kwargs)

    return run_there


def follow(redraw: Callable[[], Any]) -> None:
    """Call ``redraw`` when the wallet changed, while the page or the tile shows."""
    seen = {"version": state.version}

    async def check() -> None:
        if seen["version"] != state.version:
            seen["version"] = state.version
            result = redraw()
            if isawaitable(result):
                await result

    ui.timer(0.5, check)


# -- the page ------------------------------------------------------------------------------------------


@app.page("/", title="Boost & Trust")
async def index() -> None:
    if not await app.modules_available(NEEDS):
        return
    with ui.column().classes("w-full max-w-3xl mx-auto gap-4 p-4"):
        body = ui.column().classes("w-full gap-4")

        def draw() -> None:
            body.clear()
            with body:
                _wallet()

        draw()
        follow(draw)
        History().build()
    await run.io_bound(refresh)


def _wallet() -> None:
    if state.wallet is None:
        if state.error:
            with ui.card().classes("w-full items-center gap-2 p-6").mark("points-unavailable"):
                ui.icon("link_off", size="lg").classes("opacity-60")
                ui.label(state.error).classes("text-center")
                ui.button("Try again", on_click=lambda: run.io_bound(refresh)).props("flat")
        else:
            ui.spinner().classes("self-center")
        return
    with ui.row().classes("w-full gap-4 items-stretch"):
        for kind in state.kinds.values():
            held = balance(kind.name)
            with ui.card().classes("grow basis-64 gap-1").mark(f"points-kind-{kind.name}"):
                with ui.row().classes("items-center gap-2 no-wrap"):
                    ui.icon(kind.icon or "toll", size="md", color="primary")
                    ui.label(number(held.amount)).classes("text-h4").mark(f"points-amount-{kind.name}")
                    ui.label(kind.title).classes("text-lg opacity-80")
                ui.label(kind.description).classes("text-sm opacity-70")
                if kind.gives and (got := state.kinds.get(kind.gives)):
                    each = f"{kind.per} {kind.title.lower()} give 1 {got.title.lower()}"
                    waiting = f" ({held.rest} received, waiting for the next)" if held.rest else ""
                    ui.label(each + waiting).classes("text-sm opacity-70")
                    ui.space()
                    ui.button(
                        "Give", icon="volunteer_activism", on_click=lambda _e, k=kind.name: give_dialog(kind=k)
                    ).mark(f"points-give-{kind.name}").set_enabled(held.amount > 0)
                elif held.earned:
                    ui.label(f"{number(held.earned)} received in total").classes("text-sm opacity-70")
    for rule in state.wallet.rules:
        with ui.card().classes("w-full gap-1").mark(f"points-rule-{rule.name}"):
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("local_fire_department", size="sm", color="primary")
                ui.label(rule.title).classes("text-lg")
                ui.space()
                if rule.available > 0:
                    ui.button(f"Get {number(rule.available)}", on_click=claim).mark(f"points-claim-{rule.name}")
                elif streak := rule.state.get("streak"):
                    ui.label(f"{streak} {'day' if streak == 1 else 'days'} in a row").mark("points-streak")
            ui.label(rule.description).classes("text-sm opacity-70")
    notify = ui.switch("Tell me when I earn points", value=current_preferences().notify).mark("points-notify")
    notify.on_value_change(lambda e: preferences.save(current_preferences().model_copy(update={"notify": e.value})))


class History:
    """What came in and went out, newest first; follows the wallet."""

    def __init__(self) -> None:
        self.moves: list[points.Move] = []
        self.next: int | None = None

    def build(self) -> None:
        self.box = ui.column().classes("w-full gap-0")
        follow(self.reload)

    async def reload(self) -> None:
        self.moves, self.next = [], None
        if state.wallet is None:
            self.box.clear()
            return
        await self.more()

    async def more(self) -> None:
        try:
            org, _status = await run.io_bound(points_org)
            page = await run.io_bound(org.query, points.history, {"limit": 30, "before": self.next})
        except Exception as e:  # noqa: BLE001 - said where the history would be
            self.box.clear()
            with self.box:
                ui.label(in_words(e)).classes("text-negative")
            return
        self.moves += page.moves
        self.next = page.next
        self.draw()

    def draw(self) -> None:
        self.box.clear()
        with self.box:
            ui.label("History").classes("text-lg")
            if not self.moves:
                ui.label("Nothing yet.").classes("opacity-60")
            with ui.list().classes("w-full").props("dense"):
                for move in self.moves:
                    _move(move)
            if self.next is not None:
                ui.button("Older", on_click=self.more).props("flat").mark("points-older")


def _move(move: points.Move) -> None:
    kind = state.kinds.get(move.kind)
    rules = {r.name: r.title for r in state.wallet.rules} if state.wallet else {}
    who = move.other_name or "someone"
    text = {
        "earned": rules.get(move.rule, move.rule),
        "granted": move.reason or "Granted",
        "gave": f"Given to {who}",
        "received": f"From {who}",
        "spent": f"Spent in {move.app}",
    }.get(move.what, move.what)
    with ui.item().mark("points-move"):
        with ui.item_section().props("avatar"):
            ui.icon((kind.icon if kind else "") or "toll", color="primary" if move.amount > 0 else None)
        with ui.item_section():
            ui.item_label(text)
            ui.item_label(when(move.at)).props("caption")
        with ui.item_section().props("side"):
            ui.label(f"{'+' if move.amount > 0 else '−'}{number(abs(move.amount))}")


# -- giving ------------------------------------------------------------------------------------------------


def give(kind: str, amount: int, member: str) -> None:
    """Blocking. ``member``: a member id of this org."""
    org, _status = points_org()
    actor = session().query(client.people, {"members": [member]}).get(member)
    if actor is None:
        raise PointsError("They have not signed in to this org yet: they cannot receive anything.")
    org.command(points.give, {"kind": kind, "amount": amount, "to": actor})


@in_page
async def give_dialog(member: str = "", kind: str = "") -> None:
    if state.wallet is None:
        await run.io_bound(refresh)
    given = state.kinds.get(kind) or next((k for k in state.kinds.values() if k.gives), None)
    if state.wallet is None or given is None:
        ui.notify(state.error or "There is nothing to give in your points org.", type="warning")
        return
    got, has = state.kinds[given.gives or given.name], balance(given.name).amount
    s = session()
    chosen = await org_resolve(s, [f"member:{member}"]) if member else []
    with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-2").mark("points-give-dialog"):
        ui.label(f"Give {given.title.lower()}").classes("text-h6")
        to = MentionPicker(org_suggest(s), kinds={"member"}, label="To", value=chosen, multiple=False)
        to.classes("w-full").mark("points-give-to")
        amount = ui.number("How many", value=min(has, max(10, given.per)), min=1, max=has, precision=0)
        amount.classes("w-full").mark("points-give-amount")
        hint = ui.label().classes("text-sm opacity-70")
        error = ui.label().classes("text-negative text-sm").mark("points-give-error")

        def check() -> None:
            n = int(amount.value or 0)
            hint.set_text(
                f"You have {number(has)}. {given.per} {given.title.lower()} give them 1 {got.title.lower()}"
                + (f": about {number(n // given.per)}." if n else ".")
            )
            send.set_enabled(bool(to.picked) and 1 <= n <= has)

        async def go() -> None:
            send.disable()
            try:
                await run.io_bound(give, given.name, int(amount.value), to.picked[0].id.removeprefix("member:"))
            except Exception as e:  # noqa: BLE001 - said in the dialog
                error.set_text(in_words(e))
                check()
                return
            dialog.submit(True)

        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
            send = ui.button("Give", icon=given.icon or None, on_click=go).mark("points-give-send")
        to.on_value_change(lambda _e: check())
        amount.on_value_change(lambda _e: check())
        check()
    done = await dialog
    if not dialog.is_deleted:
        dialog.delete()
    if done:
        ui.notify("Given. Thank you!", type="positive")
        await run.io_bound(refresh)


# -- paying ------------------------------------------------------------------------------------------------


@in_page
async def pay_dialog(
    kind: str,
    *,
    app: str,
    what: str,
    minimum: int,
    prepare: Callable[[int], str],
    cancel: Callable[[str], None] | None,
) -> Paid | None:
    await run.io_bound(refresh)
    spent = state.kinds.get(kind)
    if state.wallet is None or spent is None:
        ui.notify(state.error or f"Your points org has no {kind}.", type="warning")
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

    with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-2").mark("points-pay-dialog"):
        ui.label(what).classes("text-h6")
        if has < minimum:
            ui.label(f"This takes at least {number(minimum)} {title}, and you have {number(has)}.").mark(
                "points-pay-short"
            )
            if giver := next((k for k in state.kinds.values() if k.gives == kind), None):
                ui.label(f"People give you {title} by giving you {giver.title.lower()}.").classes("text-sm opacity-70")
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=lambda: dialog.submit(None)).props("flat")
        else:
            amount = ui.number(f"How much {title}", value=minimum, min=minimum, max=has, precision=0)
            amount.classes("w-full").mark("points-pay-amount")
            with ui.row().classes("gap-1"):
                for n in sorted({minimum, minimum * 2, minimum * 5, minimum * 10}):
                    if n <= has:
                        ui.button(number(n), on_click=lambda _e, n=n: amount.set_value(n)).props("flat dense")
            ui.label(f"You have {number(has)}. What you spend does not come back.").classes("text-sm opacity-70")
            error = ui.label().classes("text-negative text-sm").mark("points-pay-error")

            def check() -> None:
                send.set_enabled(minimum <= int(amount.value or 0) <= has)

            async def go() -> None:
                send.disable()
                try:
                    paid = await run.io_bound(pay, int(amount.value))
                except Exception as e:  # noqa: BLE001 - said in the dialog
                    error.set_text(str(e) if not asked else f"{in_words(e)} Try again: you will not pay twice.")
                    amount.set_enabled(not asked)
                    check()
                    return
                dialog.submit(paid)

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat")
                send = ui.button("Spend", icon=spent.icon or None, on_click=go).mark("points-pay-send")
            amount.on_value_change(lambda _e: check())
            check()
    paid = await dialog
    if not dialog.is_deleted:
        dialog.delete()
    if paid is not None:
        await run.io_bound(refresh)
    return paid


# -- the widget --------------------------------------------------------------------------------------------


@app.widget(
    "balance",
    title="Boost & Trust",
    icon="rocket_launch",
    description="How many boosts and how much trust you have.",
    size=(2, 1),
)
def balance_widget() -> None:
    root = ui.row().classes("w-full h-full items-center justify-evenly no-wrap cursor-pointer overflow-hidden")
    root.style("container-type: size;").mark("points-widget").on("click", lambda: ui.navigate.to(app.url("/")))

    def draw() -> None:
        root.clear()
        with root:
            if state.wallet is None:
                ui.icon("rocket_launch", size="sm").classes("opacity-50").tooltip(state.error or "Boost & Trust")
                return
            for kind in state.kinds.values():
                with ui.row().classes("items-center gap-1 no-wrap").tooltip(kind.title):
                    size = "font-size: max(min(14cqw, 60cqh), min(14cqw, 1.5rem));"
                    ui.icon(kind.icon or "toll", color="primary").style(size)
                    ui.label(number(balance(kind.name).amount)).style(size + "line-height: 1;")

    draw()
    follow(draw)
