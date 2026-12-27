"""What the page, the dialogs and the widget share: following the wallet, and how points look."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import wraps
from inspect import isawaitable
from typing import Any

from nicegui import run, ui
from tgzr.edge.nice_apps.points.app import READ_EVERY, refresh_now_and_then, state
from tgzr.edge.nice_apps.points.colors import STREAK, color, ensure_colors, ink, lights
from tgzr.libs.nice.tools.juice import Burst, juice
from tgzr.orgs.modules.points import contract as points

CSS = """
.points-chip {
  background: linear-gradient(135deg, color-mix(in srgb, var(--chip) 65%, white), var(--chip) 60%);
  color: black; font-weight: 800; line-height: 1; cursor: pointer; user-select: none;
  box-shadow: 0 6px 18px color-mix(in srgb, var(--chip) 40%, transparent), inset 0 2px 0 rgba(255,255,255,.5);
  transition: filter .15s;
}
.points-chip:hover { filter: brightness(1.12); }
/* --share: 0 to 1, how much of what one has. The room is that of the largest. */
.points-amount-box { height: 8.5rem; }
.points-amount-now {
  font-variant-numeric: tabular-nums; font-weight: 800; line-height: 1; color: var(--ink);
  font-size: calc(3rem + 3.5rem * var(--share, 0)); transition: font-size .15s;
  text-shadow: 0 0 calc(2.5rem * var(--share, 0)) color-mix(in srgb, var(--light) calc(90% * var(--share, 0)), transparent);
}
/* The rest of a gauge: its own color, faint. No ground: what is behind the widget shows. */
.points-gauge .q-circular-progress__track { color: inherit !important; opacity: .22; }
.points-gauge-text { color: rgba(0, 0, 0, .87); }
body.body--dark .points-gauge-text { color: white; }
.points-ring circle { fill: none; stroke-width: 10; stroke-linecap: round; transform-origin: 50px 50px; }
.points-ring .points-level { transition: stroke-dasharray .8s cubic-bezier(.2,.9,.3,1.2), opacity .3s; }
"""


def ensure_css() -> None:
    ensure_colors()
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


def gone() -> bool:
    """Whether the page being built was left meanwhile (it waited for the org): nothing to add to it."""
    try:
        return ui.context.slot.parent.is_deleted
    except RuntimeError:  # freed already
        return True


def follow(redraw: Callable[[], Any], every: float = READ_EVERY) -> None:
    """Call ``redraw`` when the wallet changed, while the page or the tile shows; the wallet is
    read again each ``every`` seconds meanwhile (someone may boost the user)."""
    if gone():
        return
    seen = {"version": state.version}

    async def check() -> None:
        if seen["version"] != state.version:
            seen["version"] = state.version
            result = redraw()
            if isawaitable(result):
                await result

    ui.timer(0.5, check)
    ui.timer(every, lambda: run.io_bound(refresh_now_and_then))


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
    """How many points of ``kind``: a number that grows, glows and jumps more the more it is, with a
    step button at each end. ``marker`` is on the slider."""

    def __init__(
        self, marker: str, *, kind: str, least: int, most: int, value: int, on_change: Callable[[], Any]
    ) -> None:
        ensure_css()
        self.kind, self.least, self.most, self._on_change = kind, least, most, on_change
        with ui.row().classes("points-amount-box w-full items-center justify-center"):
            self.shown = ui.label(number(value)).classes("points-amount-now").mark("points-amount-now")
        self.shown.style(f"--ink: {ink(kind)}; --light: {color(kind)}")
        self._tenth = 0
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            self.less = ui.button(icon="remove", on_click=lambda: self.step(-1)).props("flat round dense")
            self.slider = ui.slider(min=least, max=max(least, most), value=value).classes("grow").mark(marker)
            self.slider.props('track-size="12px" thumb-size="30px" aria-label="How many"')
            self.slider.style(f"--q-primary: {ink(kind)}")
            self.more = ui.button(icon="add", on_click=lambda: self.step(1)).props("flat round dense")
        self.slider.on_value_change(lambda _e: self._moved())
        self.slider.on("change", self._released)
        self._grow()

    @property
    def value(self) -> int:
        return int(self.slider.value or 0)

    @property
    def share(self) -> float:
        """From 0 (the least) to 1 (all one has)."""
        return min(1.0, max(0.0, (self.value - self.least) / max(1, self.most - self.least)))

    @property
    def valid(self) -> bool:
        return self.least <= self.value <= self.most

    def step(self, by: int) -> None:
        self.slider.set_value(min(self.most, max(self.least, self.value + by)))

    def set_enabled(self, value: bool) -> None:
        for element in (self.less, self.slider, self.more):
            element.set_enabled(value)

    def _grow(self) -> bool:
        """The number's size and glow; whether it went up by a tenth of the way."""
        self.shown.style(f"--share: {self.share:.2f}")
        before, self._tenth = self._tenth, int(self.share * 10)
        return self._tenth > before

    def _moved(self) -> None:
        self.shown.set_text(number(self.value))
        up = self._grow()
        juice().bounce(self.shown, 0.2 + 0.7 * self.share)
        if up:
            juice().burst(self.shown, "sparks", 0.5 + 1.7 * self.share, lights(self.kind))
        self._on_change()

    def _released(self) -> None:
        """All of it is a moment; anything else sparks, more of them the more it is."""
        if self.value == self.most:
            juice().burst(self.shown, "popper", 1.6, lights(self.kind))
        juice().burst(self.shown, "stars", 0.6 + 1.6 * self.share, lights(self.kind))


def celebrate(button: ui.element, kind: str, amount: int) -> None:
    """Points left for someone, from the button that sent them: the more, the bigger."""
    size = min(3.0, 1.4 + amount / 80)
    juice().hop(button, min(1.6, 0.7 + amount / 150))
    juice().burst(button, "sparks", size, lights(kind))
    juice().burst(button, "popper", size, lights())
    if amount >= 50:
        juice().fireworks(min(5, 1 + amount // 100))
    if amount >= 200:
        juice().poppers()


def bonus(rule: points.RuleInfo) -> None:
    """How the day's points are made: ``[10] x [3] streak bonus``."""
    ensure_css()

    def chip(value: int, marker: str, name: str, burst: Burst) -> None:
        box = ui.label(number(value)).classes("points-chip rounded-2xl px-5 py-3 text-4xl")
        box.style(f"--chip: {color(name)}").mark(marker)
        box.on("click", lambda: (juice().bounce(box), juice().burst(box, burst, 1.0, lights(name))))

    with ui.row().classes("w-full items-center justify-center gap-4 py-2").mark(f"points-bonus-{rule.name}"):
        chip(rule.base, "points-bonus-base", rule.kind, "sparks")
        ui.label("×").classes("text-5xl opacity-70 leading-none")
        with ui.row().classes("items-center gap-3 no-wrap"):
            chip(rule.times, "points-bonus-times", STREAK, "stars")
            title = ui.label(rule.times_title).classes("text-lg opacity-80").mark("points-bonus-title")
            if rule.times_help:
                title.classes("underline decoration-dotted underline-offset-4 cursor-help")
                with title:
                    ui.tooltip(rule.times_help).classes("text-sm max-w-xs").mark("points-bonus-help")


def next_one(kind: points.KindInfo) -> None:
    """What was received and does not make a whole one yet: 3 of the 5 boosts of the next trust."""
    giver = giver_of(kind.name)
    if giver is None:
        return
    has = balance(giver.name).rest
    ui.linear_progress(has / giver.per, show_value=False, size="14px", color=ink(kind.name)).props("rounded").mark(
        f"points-next-{kind.name}"
    )
    ui.label(f"{has} of the {giver.per} {giver.title.lower()} of your next {kind.title.lower()}").classes(
        "text-sm opacity-70"
    )
