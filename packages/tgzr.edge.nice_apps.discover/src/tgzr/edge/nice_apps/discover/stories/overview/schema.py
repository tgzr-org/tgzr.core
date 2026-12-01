"""The overview's schema: one world shown on every slide, framed by a camera.

* **Parts** (areas, groups, boxes, people) have a place in a 1920 x 1080 world and a
  pictogram. **Links** join two parts, with a label.
* A slide is a list of :class:`Step`: the parts appearing at that step, the links shown from
  it, where the camera looks, and optionally a part it **opens** and the parts it keeps in
  **focus** (the others dim).
* **Hover** a part, or **click** it to pin it: its links among the visible parts appear with
  their labels, the parts it is not linked to dim, and the caption bar says what it is. A
  step that opens a part does the same, for presenting with a remote. Hover wins over a pin,
  a pin over the step; a click elsewhere or a key unpins.
* Between slides the camera moves from where the previous slide left it, and the parts that
  were not there pop in. Everything is CSS, generated per slide: no round trip on hover.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from nicegui import ui

from ...deck import FRAME_H, FRAME_W, MAX_STEPS, Slide, SlideContext
from ..kit import line

__all__ = ["Link", "Part", "Step", "scene_slide"]

Rect = tuple[float, float, float, float]

VIEW: Rect = (40, 150, 1840, 830)  # where the world is shown, in frame pixels
CAPTION_Y = 990
HINT = "Hover or click a part to see its connections."

CSS = """
.deck-content:has(> .ov-root) { animation: none; }
.ov-view { position: absolute; overflow: hidden; }
.ov-world { position: absolute; transform-origin: 0 0; transition: transform 0.9s ease-in-out; }
.ov-world > * { position: absolute; }
.ov-links { left: 0; top: 0; width: 100%; height: 100%; overflow: visible; pointer-events: none; }
.ov-part { pointer-events: auto; cursor: pointer; }
.ov-part > .ov-in, .ov-area > .ov-in { width: 100%; height: 100%; transition: opacity 0.3s, box-shadow 0.3s; }
.ov-area > .ov-in { border: 0.12cqw dashed color-mix(in srgb, currentColor 35%, transparent);
  background: color-mix(in srgb, currentColor 3%, transparent); border-radius: 1cqw; }
.ov-group > .ov-in { border: 1px solid color-mix(in srgb, currentColor 22%, transparent); }
.ov-actor > .ov-in { background: none !important; }
.ov-new { animation: ov-pop 0.5s ease-out 0.3s both; }
@keyframes ov-pop { from { opacity: 0; transform: scale(0.6); } }
.ov-l { opacity: 0; transition: opacity 0.3s; }
.ov-chip { position: absolute; left: 0; top: 0; transform: translate(-50%, -50%); white-space: nowrap;
  border-radius: 0.4em; padding: 0.1em 0.5em; pointer-events: none;
  border: 1px solid color-mix(in srgb, currentColor 25%, transparent); }
.ov-sym { border-radius: 50%; display: flex; align-items: center; justify-content: center;
  transition: box-shadow 0.3s; }
.ov-cap { left: 0; width: 100%; display: flex; flex-direction: column; align-items: center; text-align: center; }
.ov-cap > * { white-space: nowrap; }
.ov-sub { opacity: 0; transition: opacity 0.3s; }
.ov-caption { position: absolute; left: 0; top: 0; width: 100%; opacity: 0; transition: opacity 0.3s;
  display: flex; align-items: center; justify-content: center; gap: 0.8cqw; text-align: center; }
.ov-caption p { margin: 0; }
@media (prefers-reduced-motion: reduce) { .ov-world, .ov-new { animation: none !important; transition: none !important; } }
""" + "\n".join(
    # A part revealed at a later step pops (scales) instead of sliding.
    f".deck-stage:not(.deck-at-{n}) .ov-part.deck-from-{n} {{ transform: scale(0.6); }}"
    for n in range(2, MAX_STEPS + 1)
)

# Unpins on a click outside a part, and on any key (installed once per window).
PIN_JS = """
if (!window.tgzrOverviewPins) {
  window.tgzrOverviewPins = true;
  const unpin = () => document.querySelectorAll('.ov-root[data-pin]').forEach(r => delete r.dataset.pin);
  document.addEventListener('click', e => { if (!e.target.closest('.ov-part')) unpin(); }, true);
  document.addEventListener('keydown', unpin, true);
}
"""

_ids = itertools.count(1)


@dataclass(frozen=True)
class Part:
    id: str
    label: str
    x: float
    y: float
    w: float
    h: float
    kind: Literal["box", "group", "area", "actor"] = "box"
    icon: str = ""  # a symbol
    sub: str = ""
    info: str = ""  # the caption, when hovered, pinned or opened (markdown)
    size: float = 17  # the label's size, in world pixels

    @property
    def rect(self) -> Rect:
        return (self.x, self.y, self.w, self.h)


@dataclass(frozen=True)
class Link:
    a: str
    b: str
    label: str = ""
    both: bool = False  # arrows at both ends
    dashed: bool = False

    @property
    def key(self) -> frozenset[str]:
        return frozenset((self.a, self.b))


@dataclass(frozen=True)
class Step:
    """One step of a scene: what appears, what is shown, where the camera looks."""

    show: Sequence[str] = ()  # parts appearing at this step
    links: Sequence[tuple[str, str]] = ()  # links shown from this step (either direction)
    camera: str | Rect | None = None  # a part, or a rectangle of the world; None: as before
    open: str = ""  # a part opened at this step (its links, the caption)
    focus: Sequence[str] | None = None  # the parts kept bright at this step; None: all
    say: str = ""  # the caption at this step when nothing is hovered (markdown)


@dataclass
class _Memory:
    """Where a scene left the camera and which parts it showed, for the next slide."""

    index: int
    first: tuple[str, frozenset[str]]
    last: tuple[str, frozenset[str]]


@dataclass
class World:
    parts: dict[str, Part]
    links: list[Link]
    _by_key: dict[frozenset[str], Link] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for link in self.links:
            for end in (link.a, link.b):
                if end not in self.parts:
                    raise ValueError(f"link {link.a} -> {link.b}: no part {end!r}")
            if link.key in self._by_key:
                raise ValueError(f"two links between {link.a} and {link.b}")
            self._by_key[link.key] = link

    def link(self, a: str, b: str) -> Link:
        try:
            return self._by_key[frozenset((a, b))]
        except KeyError:
            raise ValueError(f"no link between {a!r} and {b!r}") from None


# -- geometry ------------------------------------------------------------------------------


def camera_transform(rect: Rect) -> str:
    """The world's CSS transform showing ``rect`` (world pixels) in the view."""
    x, y, w, h = rect
    vx, vy, vw, vh = VIEW
    k = min(vw / w, vh / h)
    # The world's origin is the frame's: a world point p shows at view point p - (vx, vy).
    tx = vx + vw / 2 - k * (x + w / 2)
    ty = vy + vh / 2 - k * (y + h / 2)
    return f"translate({tx / FRAME_W * 100:.4f}%, {ty / FRAME_H * 100:.4f}%) scale({k:.5f})"


def _border(r: Rect, dx: float, dy: float) -> tuple[float, float]:
    x, y, w, h = r
    cx, cy = x + w / 2, y + h / 2
    if dx == 0 and dy == 0:
        return cx, cy
    tx = (w / 2) / abs(dx) if dx else math.inf
    ty = (h / 2) / abs(dy) if dy else math.inf
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def _head(x: float, y: float, ux: float, uy: float, size: float = 14) -> str:
    bx, by = x - ux * size, y - uy * size
    px, py = -uy * size * 0.55, ux * size * 0.55
    return f'<path d="M{bx + px:.1f} {by + py:.1f} L{x:.1f} {y:.1f} L{bx - px:.1f} {by - py:.1f}" />'


@dataclass(frozen=True)
class _Node:
    """A box drawn as a big symbol with its caption under it (world pixels)."""

    cx: float  # the symbol's center
    cy: float
    r: float  # the symbol's radius, with its ring
    icon: float  # the symbol's size
    caption: Rect  # the label's estimated rectangle


def _node(part: Part) -> _Node:
    x, y, w, h = part.rect
    cap_h = part.size * 1.3
    icon = max(min(h - cap_h - 22, w * 0.45, 80), 20)
    ring = icon + 12
    top = y + (h - ring - 2 - cap_h) / 2
    tw = min(w, len(part.label) * part.size * 0.56 + 8)
    return _Node(x + w / 2, top + ring / 2, ring / 2, icon, (x + w / 2 - tw / 2, top + ring + 2, tw, cap_h))


def _exit(r: Rect, ox: float, oy: float, ux: float, uy: float) -> float:
    """How far the ray from (ox, oy) along (ux, uy) goes before leaving ``r`` (0: misses it)."""
    x, y, w, h = r
    lo, hi = -math.inf, math.inf
    for o, u, a, b in ((ox, ux, x, x + w), (oy, uy, y, y + h)):
        if u == 0:
            if not a <= o <= b:
                return 0
            continue
        t1, t2 = sorted(((a - o) / u, (b - o) / u))
        lo, hi = max(lo, t1), min(hi, t2)
    return hi if hi >= max(lo, 0) else 0


def _center(p: Part) -> tuple[float, float]:
    if p.kind == "box":
        n = _node(p)
        return n.cx, n.cy
    x, y, w, h = p.rect
    return x + w / 2, y + h / 2


def _end(p: Part, dx: float, dy: float) -> tuple[float, float]:
    """Where a link leaves ``p`` toward (dx, dy): a box's symbol (below its caption), else the border."""
    if p.kind != "box":
        return _border(p.rect, dx, dy)
    n = _node(p)
    length = math.hypot(dx, dy) or 1
    ux, uy = dx / length, dy / length
    t = max(n.r, _exit(n.caption, n.cx, n.cy, ux, uy))
    return n.cx + ux * t, n.cy + uy * t


def _segment(a: Part, b: Part) -> tuple[float, float, float, float]:
    (acx, acy), (bcx, bcy) = _center(a), _center(b)
    dx, dy = bcx - acx, bcy - acy
    x1, y1 = _end(a, dx, dy)
    x2, y2 = _end(b, -dx, -dy)
    length = math.hypot(x2 - x1, y2 - y1) or 1
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    gap = 6
    return x1 + ux * gap, y1 + uy * gap, x2 - ux * gap, y2 - uy * gap


def _inside(r: Rect, outer: Rect) -> bool:
    x, y, w, h = r
    ox, oy, ow, oh = outer
    return ox <= x and oy <= y and x + w <= ox + ow and y + h <= oy + oh


def _pct(v: float, total: float) -> str:
    return f"{v / total * 100:.4f}%"


def _place(el: ui.element, r: Rect) -> ui.element:
    x, y, w, h = r
    return el.style(
        f"left: {_pct(x, FRAME_W)}; top: {_pct(y, FRAME_H)}; width: {_pct(w, FRAME_W)}; height: {_pct(h, FRAME_H)}"
    )


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# -- the scene -----------------------------------------------------------------------------


def _at(step: int) -> str:
    """A selector for the stage at exactly ``step``."""
    sel = ".deck-stage" + (f".deck-at-{step}" if step > 1 else "")
    if step < MAX_STEPS:
        sel += f":not(.deck-at-{step + 1})"
    return sel


def _from(step: int) -> str:
    """A selector for the stage at ``step`` or after."""
    return ".deck-stage" + (f".deck-at-{step}" if step > 1 else "")


def _camera_rect(world: World, camera: str | Rect, pad: float = 30) -> Rect:
    if isinstance(camera, str):
        x, y, w, h = world.parts[camera].rect
        return (x - pad, y - pad, w + 2 * pad, h + 2 * pad)
    return camera


def scene(s: SlideContext, world: World, steps: Sequence[Step], *, title: str, chapter: str = "") -> None:
    """The schema on a slide: one :class:`Step` per slide step."""
    ui.add_css(CSS)
    uid = next(_ids)
    root_sel = f".ov-root-{uid}"
    nohover = ":not(:has(.ov-part:hover))"
    nopin = ":not([data-pin])"

    # What appears when, and the cameras.
    appears: dict[str, int] = {}
    shown_from: dict[frozenset[str], int] = {}
    cameras: list[str] = []
    camera = (0.0, 0.0, float(FRAME_W), float(FRAME_H))
    for i, step in enumerate(steps, start=1):
        for pid in step.show:
            if pid not in world.parts:
                raise ValueError(f"{title}: no part {pid!r}")
            appears.setdefault(pid, i)
        if step.camera is not None:
            camera = _camera_rect(world, step.camera)
        cameras.append(camera_transform(camera))
        for a, b in step.links:
            shown_from.setdefault(world.link(a, b).key, i)
        for pid in (step.open, *(step.focus or ())):
            if pid and pid not in appears:
                raise ValueError(f"{title}, step {i}: {pid!r} is not shown yet")
    links = [link for link in world.links if link.a in appears and link.b in appears]
    for key, i in shown_from.items():
        a, b = sorted(key)
        if max(appears[a], appears[b]) > i:
            raise ValueError(f"{title}, step {i}: the link {a} - {b} is shown before its parts")
    neighbors: dict[str, set[str]] = {pid: set() for pid in appears}
    for link in links:
        neighbors[link.a].add(link.b)
        neighbors[link.b].add(link.a)

    # Where the previous slide left the camera, and its parts (none pop again).
    memory: _Memory | None = getattr(s.deck, "_overview_memory", None)
    index = s.deck.index
    before: tuple[str, frozenset[str]] | None = None
    if memory is not None and memory.index != index:
        before = memory.last if memory.index < index else memory.first
    visible_first = frozenset(p for p, i in appears.items() if i == 1)
    s.deck._overview_memory = _Memory(  # type: ignore[attr-defined]
        index, (cameras[0], visible_first), (cameras[-1], frozenset(appears))
    )
    entering_at = s.deck.step  # 1 going forward, the last step coming back
    old_parts = before[1] if before else frozenset()

    # A group shows a big faint pictogram until a part inside it appears (0: never).
    ghosts: dict[str, int] = {}
    for gid in appears:
        g = world.parts[gid]
        if g.kind != "group" or not g.icon:
            continue
        inside = [appears[p] for p in appears if p != gid and _inside(world.parts[p].rect, g.rect)]
        first = min(inside, default=0)
        if first != 1:
            ghosts[gid] = first or MAX_STEPS + 1

    # -- the CSS of this slide
    rules: list[str] = [f"{root_sel} .ov-world {{ transform: {cameras[0]}; }}"]
    for i in range(2, len(cameras) + 1):
        if cameras[i - 1] != cameras[i - 2]:
            rules.append(f"{_from(i)} {root_sel} .ov-world {{ transform: {cameras[i - 1]}; }}")
    if before is not None and before[0] != cameras[entering_at - 1]:
        rules.append(f"@keyframes ov-cam-{uid} {{ from {{ transform: {before[0]}; }} }}")
        rules.append(f"{root_sel} .ov-world {{ animation: ov-cam-{uid} 0.9s ease-in-out; }}")
    for key, i in shown_from.items():
        # Shown from step i: its line from then on; its label only while one of its parts is active.
        a, b = sorted(key)
        rules.append(f"{_from(i)} {root_sel} .ov-line.ov-k-{a}-{b} {{ opacity: 0.85; }}")
    for gid, first in ghosts.items():
        if first <= len(steps):
            rules.append(f"{_from(first)} {root_sel} .ov-ghost-{gid} {{ opacity: 0; }}")
    hint_steps = [i for i, st in enumerate(steps, start=1) if st.say]
    for i in range(1, len(steps) + 1):
        target = f".ov-say-{i}" if i in hint_steps else ".ov-hint"
        rules.append(f"{_at(i)} {root_sel} {target} {{ opacity: 0.85; }}")
    for i, st in enumerate(steps, start=1):
        if st.focus is not None:
            keep = "".join(f":not(.ov-p-{p})" for p in st.focus)
            rules.append(f"{_at(i)} {root_sel}{nohover}{nopin} .ov-part{keep} > .ov-in {{ opacity: 0.25; }}")
    for pid in appears:
        part = world.parts[pid]
        if part.kind == "area":
            continue
        actives = [f"{root_sel}:has(.ov-p-{pid}:hover)", f'{root_sel}[data-pin="{pid}"]{nohover}']
        actives += [f"{_at(i)} {root_sel}{nohover}{nopin}" for i, st in enumerate(steps, start=1) if st.open == pid]
        on = ", ".join(f"{a} .ov-l-{pid}" for a in actives)
        off = ", ".join(f"{a} .ov-l:not(.ov-l-{pid})" for a in actives)
        keep = f":not(.ov-p-{pid}):not(.ov-nb-{pid})"
        dim = ", ".join(f"{a} .ov-part{keep} > .ov-in" for a in actives)
        ring = ", ".join(f"{a} .ov-p-{pid} .ov-ring" for a in actives)
        sub = ", ".join(f"{a} .ov-p-{pid} .ov-sub" for a in actives)
        caption = ", ".join(f"{a} .ov-info-{pid}" for a in actives)
        quiet = ", ".join(f"{a} .ov-hint, {a} .ov-say" for a in actives)
        rules += [
            f"{on} {{ opacity: 1; }}",
            f"{off} {{ opacity: 0; }}",
            f"{dim} {{ opacity: 0.22; }}",
            f"{ring} {{ box-shadow: 0 0 0 0.2cqw var(--q-accent); }}",
            f"{quiet} {{ opacity: 0 !important; }}",
            f"{caption} {{ opacity: 1; }}",
            f"{sub} {{ opacity: 0.7; }}",
        ]

    vx, vy, vw, vh = VIEW
    with s.box(0, 0, FRAME_W, FRAME_H, interactive=False).classes(f"ov-root ov-root-{uid}").mark("overview-schema"):
        ui.html(f"<style>{chr(10).join(rules)}</style>", sanitize=False).classes("hidden")
        with (
            ui.element("div")
            .classes("ov-view")
            .style(
                f"left: {_pct(vx, FRAME_W)}; top: {_pct(vy, FRAME_H)}; width: {_pct(vw, FRAME_W)}; height: {_pct(vh, FRAME_H)}"
            )
        ):
            world_el = ui.element("div").classes("ov-world")
            world_el.style(
                f"left: {-vx / vw * 100:.4f}%; top: {-vy / vh * 100:.4f}%; "
                f"width: {FRAME_W / vw * 100:.4f}%; height: {FRAME_H / vh * 100:.4f}%"
            )
            drawn_links = False
            with world_el:
                # Areas and groups under the links, boxes and people over them, labels on top.
                order = {"area": 0, "group": 1, "box": 2, "actor": 2}
                ordered = sorted(appears, key=lambda p: (order[world.parts[p].kind], list(world.parts).index(p)))
                for pid in ordered:
                    part = world.parts[pid]
                    if order[part.kind] == 2 and not drawn_links:
                        _links_svg(s, world, links, appears)
                        drawn_links = True
                    nb = neighbors[pid] if part.kind != "area" else set()
                    _part(s, part, appears[pid], pid not in old_parts, nb, ghosts.get(pid, 0))
                if not drawn_links:
                    _links_svg(s, world, links, appears)
                for link in links:
                    _chip(s, world, link, appears)
        with s.box(160, CAPTION_Y, 1600, 70, interactive=False).classes("ov-captions"):
            line(s, HINT, 24, "ov-caption ov-hint italic")
            for i in hint_steps:
                with ui.element("div").classes(f"ov-caption ov-say ov-say-{i}").style(f"font-size: {s.size(27)}"):
                    ui.markdown(steps[i - 1].say)
            for pid in appears:
                part = world.parts[pid]
                if part.info:
                    with ui.element("div").classes(f"ov-caption ov-info-{pid}").style(f"font-size: {s.size(25)}"):
                        if part.icon:
                            s.icon(part.icon, 44)
                        ui.markdown(f"**{part.label}**: {part.info}")
    if chapter:
        s.text(chapter, 0, 28, FRAME_W, size=26, align="center", classes="opacity-70 font-bold ov-chapter text-accent")
    s.title(title, y=62, size=56)
    ui.run_javascript(PIN_JS)


def _part(s: SlideContext, part: Part, step: int, new: bool, neighbors: set[str], ghost: int = 0) -> None:
    el = _place(ui.element("div"), part.rect)
    if part.kind == "area":
        el.classes("ov-area")
    else:
        el.classes(f"ov-part ov-{part.kind} ov-p-{part.id} " + " ".join(f"ov-nb-{n}" for n in sorted(neighbors)))
        el.on(
            "click",
            js_handler=f"(e) => {{ const r = e.currentTarget.closest('.ov-root'); "
            f"if (r.dataset.pin === '{part.id}') delete r.dataset.pin; else r.dataset.pin = '{part.id}'; }}",
        )
        el.mark(f"overview-part-{part.id}")
    if step > 1:
        s.reveal(el, step)
    elif new:
        el.classes("ov-new")
    with el:
        if part.kind == "area":
            with ui.element("div").classes("ov-in"):
                with ui.row().classes("items-center no-wrap gap-[0.5cqw]").style(f"padding: {s.size(10)} {s.size(18)}"):
                    s.icon(part.icon, 40)
                    line(s, part.label, 30, "font-bold opacity-80")
        elif part.kind == "group":
            with ui.element("div").classes("ov-in ov-ring tgzr-drawer rounded-borders relative"):
                if ghost:
                    size = min(part.w, part.h) * 0.45
                    with (
                        ui.element("div")
                        .classes(f"ov-ghost ov-ghost-{part.id} absolute inset-0 flex items-center justify-center")
                        .style("opacity: 0.14; transition: opacity 0.4s")
                    ):
                        s.icon(part.icon, size)
                with ui.row().classes("items-center no-wrap gap-[0.5cqw]").style(f"padding: {s.size(10)} {s.size(14)}"):
                    if part.icon:
                        s.icon(part.icon, part.size * 1.6)
                    line(s, part.label, part.size, "font-bold")
                    if part.sub:
                        line(s, part.sub, part.size * 0.7, "opacity-70")
        elif part.kind == "actor":
            with ui.column().classes("ov-in ov-ring items-center justify-center gap-0 no-wrap"):
                s.icon(part.icon, part.w * 0.75)
                line(s, part.label, part.size, "font-bold")
        else:
            # A big symbol, its caption under it; links point at the symbol.
            n = _node(part)
            x, y, w, h = part.rect
            ring = 2 * n.r
            with ui.element("div").classes("ov-in relative"):
                with (
                    ui.element("div")
                    .classes("ov-sym ov-ring absolute")
                    .style(
                        f"left: {_pct(n.cx - n.r - x, w)}; top: {_pct(n.cy - n.r - y, h)}; "
                        f"width: {_pct(ring, w)}; height: {_pct(ring, h)}"
                    )
                ):
                    if part.icon:
                        s.icon(part.icon, n.icon)
                with ui.element("div").classes("ov-cap absolute").style(f"top: {_pct(n.caption[1] - y, h)}"):
                    line(s, part.label, part.size, "font-bold leading-tight")
                    if part.sub:
                        line(s, part.sub, part.size * 0.75, "ov-sub leading-tight")


def _link_classes(link: Link) -> str:
    a, b = sorted((link.a, link.b))
    return f"ov-l ov-l-{link.a} ov-l-{link.b} ov-k-{a}-{b}"


def _links_svg(s: SlideContext, world: World, links: Sequence[Link], appears: dict[str, int]) -> None:
    groups: list[str] = []
    for link in links:
        a, b = world.parts[link.a], world.parts[link.b]
        x1, y1, x2, y2 = _segment(a, b)
        length = math.hypot(x2 - x1, y2 - y1) or 1
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        dash = ' stroke-dasharray="10 8"' if link.dashed else ""
        parts = [f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"{dash} />', _head(x2, y2, ux, uy)]
        if link.both:
            parts.append(_head(x1, y1, -ux, -uy))
        step = max(appears[link.a], appears[link.b])
        reveal = f' class="deck-reveal deck-from-{step}"' if step > 1 else ""
        groups.append(f'<g{reveal}><g class="ov-line {_link_classes(link)}">{"".join(parts)}</g></g>')
    ui.html(
        f'<svg style="width: 100%; height: 100%; overflow: visible" viewBox="0 0 {FRAME_W} {FRAME_H}" preserveAspectRatio="none">'
        '<g stroke="currentColor" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round">'
        + "".join(groups)
        + "</g></svg>",
        sanitize=False,
    ).classes("ov-links")


def _chip(s: SlideContext, world: World, link: Link, appears: dict[str, int]) -> None:
    if not link.label:
        return
    x1, y1, x2, y2 = _segment(world.parts[link.a], world.parts[link.b])
    anchor = _place(ui.element("div"), ((x1 + x2) / 2, (y1 + y2) / 2, 0, 0))
    step = max(appears[link.a], appears[link.b])
    if step > 1:
        s.reveal(anchor, step)
    with anchor:
        ui.label(link.label).classes(f"ov-chip tgzr-drawer {_link_classes(link)}").style(f"font-size: {s.size(13)}")


def scene_slide(
    world: World,
    title: str,
    steps: Sequence[Step],
    *,
    notes: str,
    chapter: str = "",
    outline: str = "",
    extra: Callable[[SlideContext], Any] | None = None,
) -> Slide:
    """A slide showing the schema (``outline``: its title in the outline, default ``title``)."""

    def render(s: SlideContext) -> None:
        scene(s, world, steps, title=title, chapter=chapter)
        if extra is not None:
            extra(s)

    return Slide(title=outline or title, render=render, steps=len(steps), notes=notes)
