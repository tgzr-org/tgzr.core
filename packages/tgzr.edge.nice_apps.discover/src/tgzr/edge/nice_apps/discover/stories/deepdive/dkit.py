"""Slide parts of the Tech Deep Dive: chapter dividers, concept slides (used / built / for
developers), bullet points, code boxes and diagrams whose boxes explain themselves on hover.

Everything stays inside x 160-1760, y 90-990 of the 1920 x 1080 frame, like the other stories.
A slide gives its details in its speaker notes (N): the slide shows the shape, the notes say it all.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from nicegui import ui

from ...deck import SlideContext
from ..kit import line

__all__ = ["Edge", "Node", "chapter", "code", "concept", "diagram", "points", "split", "stack"]

CSS = """
.dd-code .codehilite, .dd-code pre, .dd-code code { font-size: inherit !important; line-height: 1.35; }
.dd-code pre { margin: 0; padding: 0.6em 0.8em; white-space: pre; overflow: hidden; }
.dd-code .nicegui-code { width: 100%; }
.dd-points ul { margin: 0; padding-left: 1.1em; }
.dd-points li { margin: 0.25em 0; }
.dd-points p { margin: 0; }
.dd-col { flex-wrap: nowrap !important; overflow: hidden; }
.dd-col code { overflow-wrap: anywhere; }
.dd-points code, .dd-col code { font-size: 0.9em; padding: 0 0.2em; border-radius: 0.2em;
  background: color-mix(in srgb, currentColor 10%, transparent); }
.dd-node { cursor: help; transition: box-shadow 0.2s, transform 0.2s; }
.dd-node:hover { box-shadow: 0 0 0 0.15cqw var(--q-accent); transform: translateY(-0.1cqw); }
.dd-accent { border: 0.15cqw solid var(--q-accent) !important; }
.dd-col-head { color: var(--q-accent); }
"""


def _css() -> None:
    ui.add_css(CSS)


# -- text ----------------------------------------------------------------------------------


def points(
    s: SlideContext,
    items: Sequence[str],
    *,
    x: float = 200,
    y: float = 230,
    w: float = 1520,
    size: float = 30,
    step: int = 1,
    each_step: bool = False,
) -> ui.element:
    """Bullet points (markdown: **bold**, `code`), all at ``step``, or one per step from it."""
    _css()
    with (
        s.box(x, y, w, None, step=step, interactive=False)
        .classes("dd-points")
        .style(f"font-size: {s.size(size)}") as box
    ):
        for i, item in enumerate(items):
            el = ui.markdown(f"- {item}")
            if each_step:
                s.reveal(el, step + i)
    return box


def chapter(s: SlideContext, number: int, title: str, intro: str, topics: Sequence[str]) -> None:
    """A chapter's first slide: its number, title, one sentence, and its topics (step 2)."""
    _css()
    s.text(f"Chapter {number}", 160, 250, 1600, size=40, align="center", classes="opacity-70 dd-col-head font-bold")
    s.title(title, y=330, size=96)
    s.text(intro, 260, 490, 1400, size=36, align="center", classes="opacity-80")
    with s.box(260, 680, 1400, 200, step=2, interactive=False).classes(
        "flex justify-center flex-wrap content-start gap-[0.8cqw]"
    ):
        for topic in topics:
            line(s, topic, 28, "rounded-full border border-current/30").style(f"padding: {s.size(8)} {s.size(22)}")


COLUMNS = (("person", "How it is used"), ("cube", "How it is built"), ("code", "For developers"))


def concept(
    s: SlideContext,
    title: str,
    *,
    used: Sequence[str],
    built: Sequence[str],
    dev: Sequence[str],
    subtitle: str = "",
    size: float = 25,
) -> None:
    """The deep dive's core slide: three columns revealed one per step (3 steps)."""
    _css()
    s.title(title)
    if subtitle:
        s.text(subtitle, 160, 185, 1600, size=30, align="center", classes="opacity-70")
    for i, ((icon, head), items) in enumerate(zip(COLUMNS, (used, built, dev), strict=True)):
        with (
            s.box(160 + i * 540, 260, 520, 700, step=i + 1, interactive=False)
            .classes("tgzr-drawer relative rounded-borders flex flex-col gap-[0.5cqw] dd-col dd-points")
            .style(f"padding: {s.size(26)}; font-size: {s.size(size)}")
        ):
            with ui.row().classes("items-center no-wrap gap-[0.6cqw]"):
                s.icon(icon, 46)
                line(s, head, 30, "font-bold dd-col-head")
            for item in items:
                ui.markdown(f"- {item}")


def code(
    s: SlideContext,
    source: str,
    x: float,
    y: float,
    w: float,
    h: float | None = None,
    *,
    lang: str = "python",
    caption: str = "",
    step: int = 1,
    size: float = 21,
) -> ui.element:
    """A code box (highlighted, selectable, with a copy button), an optional caption above it."""
    _css()
    with (
        s.box(x, y, w, h, step=step, interactive=True)
        .classes("tgzr-drawer relative rounded-borders flex flex-col dd-code")
        .style(f"padding: {s.size(10)}; font-size: {s.size(size)}") as box
    ):
        if caption:
            line(s, caption, size * 0.95, "opacity-70 font-bold").style(f"padding: 0 {s.size(10)}")
        ui.code(source.strip("\n"), language=lang).classes("w-full")
    return box


def split(
    s: SlideContext,
    title: str,
    items: Sequence[str],
    source: str,
    *,
    lang: str = "python",
    caption: str = "",
    code_step: int = 2,
    size: float = 27,
    code_size: float = 20,
    left_w: float = 640,
) -> None:
    """Points on the left, code on the right (from ``code_step``)."""
    s.title(title)
    points(s, items, x=160, y=230, w=left_w, size=size)
    code(
        s,
        source,
        160 + left_w + 40,
        230,
        1600 - left_w - 40,
        lang=lang,
        caption=caption,
        step=code_step,
        size=code_size,
    )


# -- diagrams ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Node:
    """A box of a diagram; ``info`` shows on hover."""

    id: str
    label: str
    x: float
    y: float
    w: float = 280
    h: float = 110
    info: str = ""
    icon: str = ""  # a symbol
    sub: str = ""  # a smaller second line
    step: int = 1
    accent: bool = False


@dataclass(frozen=True)
class Edge:
    """An arrow from one node to another (``both``: arrows at both ends)."""

    a: str
    b: str
    label: str = ""
    step: int = 1
    dashed: bool = False
    both: bool = False


def _border(n: Node, dx: float, dy: float) -> tuple[float, float]:
    """Where the ray from the node's center towards (dx, dy) leaves its box."""
    cx, cy = n.x + n.w / 2, n.y + n.h / 2
    if dx == 0 and dy == 0:
        return cx, cy
    tx = (n.w / 2) / abs(dx) if dx else math.inf
    ty = (n.h / 2) / abs(dy) if dy else math.inf
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def _head(x: float, y: float, ux: float, uy: float, size: float = 16) -> str:
    """An arrowhead at (x, y) pointing along the unit vector (ux, uy)."""
    bx, by = x - ux * size, y - uy * size
    px, py = -uy * size * 0.55, ux * size * 0.55
    return f'<path d="M{bx + px:.1f} {by + py:.1f} L{x:.1f} {y:.1f} L{bx - px:.1f} {by - py:.1f}" />'


def diagram(s: SlideContext, nodes: Sequence[Node], edges: Sequence[Edge] = ()) -> None:
    """Boxes and arrows; hovering a box shows its ``info``."""
    _css()
    by_id = {n.id: n for n in nodes}
    by_step: dict[int, list[str]] = {}
    for e in edges:
        a, b = by_id[e.a], by_id[e.b]
        dx, dy = (b.x + b.w / 2) - (a.x + a.w / 2), (b.y + b.h / 2) - (a.y + a.h / 2)
        x1, y1 = _border(a, dx, dy)
        x2, y2 = _border(b, -dx, -dy)
        length = math.hypot(x2 - x1, y2 - y1) or 1
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        gap = 8
        x1, y1, x2, y2 = x1 + ux * gap, y1 + uy * gap, x2 - ux * gap, y2 - uy * gap
        dash = ' stroke-dasharray="10 8"' if e.dashed else ""
        parts = [f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"{dash} />', _head(x2, y2, ux, uy)]
        if e.both:
            parts.append(_head(x1, y1, -ux, -uy))
        if e.label:
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            ox, oy = -uy * 16, ux * 16  # beside the line: above it, or left of a steep one
            if oy > 0 or (abs(ox) > abs(oy) and ox > 0):
                ox, oy = -ox, -oy
            anchor = "end" if abs(ox) > abs(oy) * 0.5 and ox < 0 else "middle"
            my += 8 if anchor == "end" else -4  # the text's middle beside the line
            parts.append(
                f'<text x="{mx + ox:.1f}" y="{my + oy:.1f}" text-anchor="{anchor}" font-size="22" '
                f'fill="currentColor" stroke="none" opacity="0.85">{_escape(e.label)}</text>'
            )
        by_step.setdefault(max(e.step, a.step, b.step), []).extend(parts)
    for step, parts in sorted(by_step.items()):
        s.art(
            '<g stroke="currentColor" stroke-width="3" fill="none" opacity="0.75" stroke-linecap="round">'
            + "".join(parts)
            + "</g>",
            step=step,
        )
    for n in nodes:
        with (
            s.box(n.x, n.y, n.w, n.h, step=n.step, interactive=True)
            .classes(
                "tgzr-drawer relative rounded-borders flex items-center justify-center no-wrap gap-[0.6cqw] dd-node"
                + (" dd-accent" if n.accent else "")
            )
            .style(f"padding: {s.size(12)}")
        ):
            if n.icon:
                s.icon(n.icon, min(56, n.h * 0.5))
            with ui.column().classes("gap-0 items-center text-center"):
                line(s, n.label, 26, "font-bold leading-tight")
                if n.sub:
                    line(s, n.sub, 19, "opacity-70 leading-tight font-mono")
            if n.info:
                ui.tooltip(n.info).props('max-width="28em"').classes("text-body2")


def stack(
    s: SlideContext,
    layers: Sequence[tuple[str, str, str]],
    *,
    x: float = 260,
    y: float = 230,
    w: float = 1400,
    h: float = 100,
    gap: float = 18,
    first_step: int = 1,
) -> None:
    """Layers from top to bottom (label, sub, hover info), one revealed per step."""
    nodes = [
        Node(f"l{i}", label, x, y + i * (h + gap), w, h, info=info, sub=sub, step=first_step + i)
        for i, (label, sub, info) in enumerate(layers)
    ]
    diagram(s, nodes)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
