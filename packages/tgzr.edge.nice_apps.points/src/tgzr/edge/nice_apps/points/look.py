"""What the page, the dialogs and the widget share: following the wallet, and how points look."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import wraps
from inspect import isawaitable
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.points.app import READ_EVERY, refresh_now_and_then, state
from tgzr.libs.nice.tools.juice import juice
from tgzr.orgs.modules.points import contract as points

CSS = """
.points-chip {
  background: linear-gradient(135deg, var(--q-primary), color-mix(in srgb, var(--q-primary) 55%, #ff5d73));
  color: white; font-weight: 800; line-height: 1; cursor: pointer; user-select: none;
  box-shadow: 0 6px 18px color-mix(in srgb, var(--q-primary) 45%, transparent), inset 0 2px 0 rgba(255,255,255,.35);
  transition: filter .15s;
}
.points-chip:hover { filter: brightness(1.12); }
.points-chip-hot { background: linear-gradient(135deg, #ffb547, #ff5d73); box-shadow: 0 6px 18px rgba(255,120,80,.45),
  inset 0 2px 0 rgba(255,255,255,.35); }
.points-amount-now { font-variant-numeric: tabular-nums; font-weight: 800; line-height: 1; }
"""


def ensure_css() -> None:
    client = ui.context.client
    if not getattr(client, "_points_css", False):
        ui.add_css(CSS)
        client._points_css = True  # type: ignore[attr-defined]


def number(n: int) -> str:
    return f"{n:,}".replace(",", " ")  # a narrow space: 1 250


def when(t: datetime) -> str:
    local, now = t.astimezone(), datetime.now().astimezone()
    if local.date() == now.date():
        return local.strftime("%H:%M")
    return local.strftime("%b %d, %H:%M" if local.year == now.year else "%Y-%m-%d")


def balance(kind: str) -> points.Balance:
    held = state.wallet.balances.get(kind) if state.wallet else None
    return held or points.Balance(kind=kind, amount=0, earned=0)


def giver_of(kind: str) -> points.KindInfo | None:
    """The kind that gives ``kind`` to the person it is given to (boosts give trust)."""
    return next((k for k in state.kinds.values() if k.gives == kind), None)


def in_page(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run an async handler in the page itself: the button that started it, the dialog it opens
    and what it notifies outlive a redraw of what the button is in."""

    @wraps(fn)
    async def run_there(*args: Any, **kwargs: Any) -> Any:
        with ui.context.client.content:
            return await fn(*args, **kwargs)

    return run_there


def follow(redraw: Callable[[], Any]) -> None:
    """Call ``redraw`` when the wallet changed, while the page or the tile shows; the wallet is
    read again now and then meanwhile (someone may boost the user)."""
    seen = {"version": state.version}

    async def check() -> None:
        if seen["version"] != state.version:
            seen["version"] = state.version
            result = redraw()
            if isawaitable(result):
                await result

    ui.timer(0.5, check)
    ui.timer(READ_EVERY, lambda: run.io_bound(refresh_now_and_then))


class Rises:
    """Which points went up since the last look: something to celebrate."""

    def __init__(self) -> None:
        self._before = self._now()

    @staticmethod
    def _now() -> dict[str, int] | None:
        return {k: b.amount for k, b in state.wallet.balances.items()} if state.wallet else None

    def risen(self) -> list[str]:
        before, now = self._before, self._now()
        if now is not None:  # an error in between is not a rise from nothing
            self._before = now
        if before is None or now is None:
            return []
        return [k for k, n in now.items() if n > before.get(k, 0)]


class AmountSlider:
    """How many: a large number that jumps while one drags, with a step button at each end.
    ``marker`` is on the slider."""

    def __init__(self, marker: str, *, least: int, most: int, value: int, on_change: Callable[[], Any]) -> None:
        ensure_css()
        self.least, self.most, self._on_change = least, most, on_change
        self.shown = ui.label(number(value)).classes("points-amount-now text-6xl text-primary self-center py-2")
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            self.less = ui.button(icon="remove", on_click=lambda: self.step(-1)).props("flat round dense")
            self.slider = ui.slider(min=least, max=max(least, most), value=value).classes("grow").mark(marker)
            self.slider.props('track-size="12px" thumb-size="30px" aria-label="How many"')
            self.more = ui.button(icon="add", on_click=lambda: self.step(1)).props("flat round dense")
        self.slider.on_value_change(lambda _e: self._moved())
        self.slider.on("change", self._released)

    @property
    def value(self) -> int:
        return int(self.slider.value or 0)

    @property
    def valid(self) -> bool:
        return self.least <= self.value <= self.most

    def step(self, by: int) -> None:
        self.slider.set_value(min(self.most, max(self.least, self.value + by)))

    def set_enabled(self, value: bool) -> None:
        for element in (self.less, self.slider, self.more):
            element.set_enabled(value)

    def _moved(self) -> None:
        self.shown.set_text(number(self.value))
        juice().bounce(self.shown, 0.4)
        self._on_change()

    def _released(self) -> None:
        """All of it is a moment; anything else a few sparks."""
        juice().burst(self.shown, "popper" if self.value == self.most else "sparks")


def celebrate(button: ui.element, amount: int) -> None:
    """Points left for someone: the more, the bigger."""
    juice().burst(button, "popper", 1.5)
    if amount >= 50:
        juice().fireworks(min(5, 1 + amount // 100))
    if amount >= 200:
        juice().poppers()


def bonus(rule: points.RuleInfo) -> None:
    """How the day's points are made: ``[10] x [3] streak bonus``."""
    ensure_css()

    def chip(value: int, marker: str, hot: bool = False) -> None:
        box = ui.label(number(value)).classes("points-chip rounded-2xl px-5 py-3 text-4xl")
        box.classes("points-chip-hot" if hot else "").mark(marker)
        box.on("click", lambda: (juice().bounce(box), juice().burst(box, "stars" if hot else "sparks")))

    with ui.row().classes("w-full items-center justify-center gap-4 py-2").mark(f"points-bonus-{rule.name}"):
        chip(rule.base, "points-bonus-base")
        ui.label("×").classes("text-5xl opacity-70 leading-none")
        with ui.row().classes("items-center gap-3 no-wrap"):
            chip(rule.times, "points-bonus-times", hot=True)
            ui.label(rule.times_title).classes("text-lg opacity-80")


def next_one(kind: points.KindInfo) -> None:
    """What was received and does not make a whole one yet: 3 of the 5 boosts of the next trust."""
    giver = giver_of(kind.name)
    if giver is None:
        return
    has = balance(giver.name).rest
    ui.linear_progress(has / giver.per, show_value=False, size="14px").props("rounded").mark(f"points-next-{kind.name}")
    ui.label(f"{has} of the {giver.per} {giver.title.lower()} of your next {kind.title.lower()}").classes(
        "text-sm opacity-70"
    )
