"""Slide parts the stories share: covers, taglines, lists, message cards, the closing slide.

Every story keeps its content inside x 160-1760, y 90-990 of the 1920 x 1080 frame;
these helpers do.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from nicegui import ui
from tgzr.libs.nice import static_files

from ..deck import FRAME_W, SlideContext

__all__ = [
    "QR_CODE",
    "TAG_CSS",
    "SITE",
    "card",
    "chips",
    "cover",
    "journey",
    "line",
    "listing",
    "tagged",
    "tagline",
    "try_it",
    "versus",
    "window_with_panel",
]

SITE = "tgzr.org"  # the closing slide; the QR code (a tgzr.libs.nice asset) opens https://www.tgzr.org/
QR_CODE = "tgzr-org-qr-code.svg"
TAG_CSS = ".deck-tag { background: var(--q-accent); color: #fff; border-radius: 0.3em; padding: 0 0.3em; }"


def tagline(s: SlideContext, text: str, *, step: int = 1, y: float = 900) -> ui.element:
    """The sentence under a slide."""
    return s.text(text, 160, y, 1600, size=36, step=step, align="center", classes="opacity-90")


def line(s: SlideContext, text: str, size: float = 30, classes: str = "") -> ui.label:
    """A label inside a box, ``size`` frame pixels high."""
    return ui.label(text).classes(classes).style(f"font-size: {s.size(size)}")


def tagged(text: str) -> str:
    """HTML for a message: ``{@name}`` and ``{#entity}`` become tags (call :func:`card`, or
    add ``TAG_CSS`` to the page)."""
    return re.sub(r"\{([@#][^}]+)\}", r'<span class="deck-tag">\1</span>', text)


def cover(s: SlideContext, title: str, subtitle: str, symbols: Sequence[str]) -> None:
    """A story's first slide: the logo, its title, a subtitle, and its people (step 2)."""
    s.logo(860, 110, 200)
    s.title(title, y=370, size=80)
    s.text(subtitle, 160, 490, 1600, size=38, align="center", classes="opacity-80")
    width = 300
    x0 = (FRAME_W - width * len(symbols)) / 2
    for i, symbol in enumerate(symbols):
        s.symbol(symbol, x0 + i * width + 90, 660, 120, step=2)


def listing(
    s: SlideContext,
    items: Sequence[tuple[str, str]],
    *,
    x: float = 200,
    y: float = 240,
    w: float = 760,
    size: float = 32,
    first_step: int = 1,
    gap: float = 100,
) -> None:
    """Icon and text lines, one revealed per step from ``first_step``."""
    for i, (icon, text) in enumerate(items):
        with s.box(x, y + i * gap, w, gap - 10, step=first_step + i, interactive=False).classes(
            "flex items-center no-wrap gap-[1cqw]"
        ):
            s.icon(icon, size * 1.8)
            line(s, text, size)


def card(
    s: SlideContext,
    x: float,
    y: float,
    w: float,
    message: str,
    *,
    icon: str = "bell",
    step: int = 1,
    arrow: str | None = None,
    size: float = 24,
) -> ui.element:
    """A message or notification card: an optional arrow (``east``/``west``), an icon, and the
    message (``{@name}`` and ``{#entity}`` are shown as tags)."""
    ui.add_css(TAG_CSS)
    with (
        s.box(x, y, w, size * 3.1, step=step, interactive=False)
        .classes("tgzr-drawer relative rounded-borders flex items-center no-wrap gap-[0.6cqw] shadow-lg")
        .style(f"padding: {s.size(10)}") as box
    ):
        if arrow:
            ui.icon(arrow).classes("opacity-60").style(f"font-size: {s.size(size * 1.3)}")
        s.icon(icon, size * 1.7)
        ui.html(tagged(message), sanitize=False).classes("whitespace-nowrap").style(f"font-size: {s.size(size)}")
    return box


def window_with_panel(
    s: SlideContext,
    label: str,
    symbol: str,
    panel_title: str,
    items: Sequence[tuple[str, str]],
) -> None:
    """A window (``label`` in its title bar) with ``symbol`` and a panel listing ``items``
    (icon, text) at step 2."""
    s.symbol("window", 460, 210, 1000)
    s.text(label, 640, 226, 600, size=28, classes="opacity-70")
    s.symbol(symbol, 590, 400, 280)
    with (
        s.box(980, 340, 400, None, step=2, interactive=False)  # as tall as its items
        .classes("tgzr-drawer relative rounded-borders flex flex-col gap-[1cqw]")
        .style(f"padding: {s.size(24)}")
    ):
        line(s, panel_title, 32, "font-bold")
        for icon, text in items:
            with ui.row().classes("items-center no-wrap gap-[0.8cqw]"):
                s.icon(icon, 44)
                line(s, text, 28)


def try_it(s: SlideContext, title: str = "Try it today") -> None:
    """The closing slide: where to get TGZR, with the QR code."""
    static_files.register()  # the QR code (served with the TGZR assets)
    s.logo(880, 90, 160)
    s.title(title, y=280, size=72)
    s.image("/" + static_files.get_asset_ref("tgzr", QR_CODE), 480, 430, 360)
    s.symbol("download", 960, 470, 80)
    s.text(SITE, 1070, 455, 700, size=72, classes="font-bold")
    s.text("Sign up, download, and you are in.", 960, 610, 800, size=36, classes="opacity-80")


def versus(
    s: SlideContext,
    pairs: Sequence[tuple[str, str]],
    *,
    before: str = "Without TGZR",
    after: str = "With TGZR",
    y: float = 230,
    gap: float = 110,
) -> None:
    """Two columns, the old way and the TGZR way: one pair revealed per step."""
    s.text(before, 200, y, 700, size=34, classes="opacity-60 font-bold")
    s.text(after, 1020, y, 700, size=34, classes="font-bold text-accent")
    for i, (old, new) in enumerate(pairs):
        row_y = y + 90 + i * gap
        with s.box(200, row_y, 760, gap - 20, step=1 + i, interactive=False).classes(
            "flex items-center no-wrap gap-[1cqw] opacity-60"
        ):
            ui.icon("close").style(f"font-size: {s.size(40)}")
            line(s, old, 30)
        with s.box(1020, row_y, 740, gap - 20, step=1 + i, interactive=False).classes(
            "flex items-center no-wrap gap-[1cqw]"
        ):
            s.icon("check", 52)
            line(s, new, 30)


def journey(
    s: SlideContext,
    steps: Sequence[tuple[str, str]],
    *,
    y: float = 300,
    first_step: int = 1,
    size: float = 130,
) -> None:
    """A row of steps (symbol, label) with arrows between them, one revealed per step."""
    width = 1600 / len(steps)
    for i, (symbol, label) in enumerate(steps):
        x = 160 + i * width
        step = first_step + i
        s.symbol(symbol, x + (width - size) / 2, y, size, step=step)
        s.text(label, x + 10, y + size + 40, width - 20, size=30, step=step, align="center")
        if i:
            ax = x - 30
            s.art(
                f'<path d="M{ax} {y + size / 2} h60 M{ax + 46} {y + size / 2 - 12} L{ax + 60} {y + size / 2} '
                f'L{ax + 46} {y + size / 2 + 12}" stroke="currentColor" stroke-width="4" fill="none" opacity="0.5"/>',
                step=step,
            )


def chips(s: SlideContext, texts: Sequence[str], *, size: float = 28) -> None:
    """Rounded labels, inside a box (a flex row)."""
    for text in texts:
        line(s, text, size, "rounded-full border border-current/30").style(f"padding: {s.size(8)} {s.size(22)}")
