"""The deck: one story shown slide by slide, on a 16:9 stage scaled to the screen.

* Next: → / Space / PageDown (presentation remotes), or a click on the right
  two thirds of the slide. Back: ← / Shift+Space / PageUp, or a click on the
  left third. A slide with steps reveals them one by one before the next slide.
* Home / End: the first / last slide. F: present (fullscreen, the shell hidden),
  Escape leaves. B or ".": black screen (again to come back). N: the speaker
  notes and the outline, beside the slide (never while presenting).
* The slide number is kept in the URL (``?slide=N``): a reload comes back to it.
* While presenting, the cursor and the controls hide after 2 s without moving.

Slides are built in a :class:`SlideContext`, in the 1920 x 1080 frame of
:mod:`.model`: every position and size is in that frame, text sizes too (in
frame pixels), so a slide looks the same on a laptop and on a projector.
Interactive parts (``interactive=True``, or anything in :meth:`SlideContext.box`)
take their own clicks; clicks elsewhere navigate.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from nicegui import ui
from nicegui.events import KeyEventArguments

from .host import DeckHost
from .model import FRAME_H, FRAME_W, MAX_STEPS, Slide, Story
from .symbols import SymbolBank

__all__ = ["CSS", "Deck", "SlideContext"]

log = logging.getLogger("tgzr.edge.nice_apps.discover")

IDLE_SECONDS = 2


def _step_rules() -> str:
    # An element of step N is hidden until the stage has the class deck-at-N.
    return "\n".join(
        f".deck-stage:not(.deck-at-{n}) .deck-from-{n} {{ opacity: 0; transform: translateY(0.8cqw); "
        "pointer-events: none !important; }"
        for n in range(2, MAX_STEPS + 1)
    )


# The page fills the space under the header (inside the client's shell), as the
# Entity Browser's page does: scoped with :has, nothing sticks to other apps' pages.
CSS = """
.q-page:has(.deck-page) { display: flex; flex-direction: column; height: 1px; }
.q-page:has(.deck-page) > .nicegui-content,
.nicegui-column:has(> .nicegui-sub-pages > .deck-page) { flex: 1 1 0; min-height: 0; flex-wrap: nowrap; }
.nicegui-sub-pages:has(> .deck-page) { flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
.deck-page { flex: 1 1 0; min-height: 0; width: 100%; }

.deck-root { position: relative; display: flex; overflow: hidden; }
.deck-root.deck-window { position: fixed; inset: 0; }
.deck-root.deck-presenting { position: fixed; inset: 0; z-index: 3000; }
.deck-area { position: relative; flex: 1 1 0; min-width: 0; container-type: size; display: flex;
  align-items: center; justify-content: center; }
.deck-notes { position: relative; width: 340px; flex: none; overflow-y: auto; padding: 12px; display: none; }
.deck-show-notes .deck-notes { display: block; }
.deck-presenting .deck-notes { display: none; }
.deck-notes .deck-current { background: color-mix(in srgb, var(--q-accent) 25%, transparent); }
.deck-stage { position: relative; aspect-ratio: 16 / 9; width: min(100cqw, calc(100cqh * 16 / 9));
  container-type: inline-size; overflow: hidden; border-radius: 0.6cqw; isolation: isolate;
  outline: 1px solid color-mix(in srgb, currentColor 12%, transparent); }
.deck-presenting .deck-stage { border-radius: 0; outline: none; }
.deck-zone { position: absolute; top: 0; height: 100%; }
.deck-zone-back { left: 0; width: 33.34%; }
.deck-zone-next { right: 0; width: 66.66%; }
.deck-content { position: absolute; inset: 0; pointer-events: none; animation: deck-fade 0.35s ease-out; }
.deck-item { position: absolute; transition: opacity 0.4s ease-out, transform 0.4s ease-out; }
.deck-reveal { transition: opacity 0.4s ease-out, transform 0.4s ease-out; }
.deck-item > svg { display: block; width: 100%; height: 100%; overflow: visible; }
/* Takes its own mouse events; clickable elements in it set their own cursor (cursor-pointer). */
.deck-interactive { pointer-events: auto; }
.deck-text { line-height: 1.2; }
.deck-black { position: absolute; inset: 0; background: #000; z-index: 20; display: none; }
.deck-blank .deck-black { display: block; }
.deck-overlay { position: absolute; z-index: 10; transition: opacity 0.4s; }
.deck-controls { top: 6px; right: 10px; gap: 6px; align-items: center; }
.deck-counter { font-variant-numeric: tabular-nums; opacity: 0.7; }
.deck-presenting .deck-controls { top: auto; bottom: 10px; }
.deck-presenting .deck-hide-presenting { display: none; }
.deck-progress { left: 0; bottom: 0; height: 3px; background: var(--q-accent); transition: width 0.3s; }
body.deck-idle .deck-presenting { cursor: none; }
body.deck-idle .deck-presenting * { cursor: none !important; }
body.deck-idle .deck-presenting .deck-overlay { opacity: 0; }
@keyframes deck-fade { from { opacity: 0; } to { opacity: 1; } }
@media (prefers-reduced-motion: reduce) {
  .deck-content, .deck-item, .deck-reveal, .deck-overlay, .deck-progress { animation: none !important; transition: none !important; }
}
""" + _step_rules()

# Hides the cursor and the controls after IDLE_SECONDS without input (installed once per window).
IDLE_JS = f"""
if (!window.tgzrDeckIdle) {{
  window.tgzrDeckIdle = true;
  let timer;
  const wake = () => {{
    document.body.classList.remove('deck-idle');
    clearTimeout(timer);
    timer = setTimeout(() => document.body.classList.add('deck-idle'), {IDLE_SECONDS * 1000});
  }};
  ['mousemove', 'mousedown', 'keydown', 'touchstart'].forEach(n => document.addEventListener(n, wake, {{passive: true}}));
  wake();
}}
"""


def _pct(v: float, total: float) -> str:
    return f"{v / total * 100:.4f}%"


def frame_size(px: float) -> str:
    """A length in frame pixels, as CSS (it scales with the stage)."""
    return f"{px / FRAME_W * 100:.4f}cqw"


class SlideContext:
    """What a slide's ``render`` builds with. Positions and sizes are frame pixels
    (x 0-1920, y 0-1080); ``step`` is the step that reveals the element (1: from
    the start)."""

    def __init__(self, deck: Deck) -> None:
        self.deck = deck
        self.symbols = deck.symbols

    @property
    def story(self) -> Story:
        return self.deck.story

    def size(self, px: float) -> str:
        """A CSS length for ``px`` frame pixels, for styling inside a box."""
        return frame_size(px)

    def _place(
        self,
        el: Any,
        x: float,
        y: float,
        w: float | None,
        h: float | None,
        step: int,
        interactive: bool,
        classes: str = "",
    ) -> Any:
        if not 1 <= step <= MAX_STEPS:
            raise ValueError(f"step {step}: between 1 and {MAX_STEPS}")
        style = f"left: {_pct(x, FRAME_W)}; top: {_pct(y, FRAME_H)};"
        if w is not None:
            style += f" width: {_pct(w, FRAME_W)};"
        if h is not None:
            style += f" height: {_pct(h, FRAME_H)};"
        el.classes(
            "deck-item" + (f" deck-from-{step}" if step > 1 else "") + (" deck-interactive" if interactive else "")
        )
        if classes:
            el.classes(classes)
        el.style(style)
        return el

    def reveal(self, el: Any, step: int) -> Any:
        """Show ``el`` (any element, in a box) from the slide's step ``step``."""
        if not 1 <= step <= MAX_STEPS:
            raise ValueError(f"step {step}: between 1 and {MAX_STEPS}")
        if step > 1:
            el.classes(f"deck-reveal deck-from-{step}")
        return el

    def box(
        self,
        x: float,
        y: float,
        w: float,
        h: float | None = None,
        *,
        step: int = 1,
        interactive: bool = True,
        classes: str = "",
    ) -> ui.element:
        """A positioned container for any NiceGUI elements (``with s.box(...):``).
        Interactive by default: clicks in it do not change the slide."""
        return self._place(ui.element("div"), x, y, w, h, step, interactive, classes)

    def symbol(
        self,
        name: str,
        x: float,
        y: float,
        w: float,
        h: float | None = None,
        *,
        step: int = 1,
        classes: str = "",
        interactive: bool = False,
    ) -> ui.html:
        """A symbol (``person``, or ``.name`` for the story's own), ``w`` wide; its
        height follows its aspect unless given. ``classes`` colors it (``text-primary``)."""
        symbol = self.symbols.get(name)
        height = h if h is not None else w * symbol.aspect
        vb = " ".join(f"{v:g}" for v in symbol.view_box)
        svg = f'<svg viewBox="{vb}" preserveAspectRatio="xMidYMid meet"><use href="#{symbol.dom_id}"/></svg>'
        el = ui.html(svg, sanitize=False).mark(f"symbol-{symbol.id}")
        return self._place(el, x, y, w, height, step, interactive, classes)

    def icon(self, name: str, size: float, *, classes: str = "") -> ui.html:
        """A symbol inside a box (not positioned), ``size`` frame pixels wide."""
        symbol = self.symbols.get(name)
        vb = " ".join(f"{v:g}" for v in symbol.view_box)
        svg = f'<svg viewBox="{vb}" style="width:100%;height:100%"><use href="#{symbol.dom_id}"/></svg>'
        el = ui.html(svg, sanitize=False).mark(f"icon-{symbol.id}")
        el.style(f"width: {frame_size(size)}; height: {frame_size(size * symbol.aspect)}; flex: none;")
        if classes:
            el.classes(classes)
        return el

    def text(
        self,
        text: str,
        x: float,
        y: float,
        w: float | None = None,
        *,
        size: float = 36,
        step: int = 1,
        classes: str = "",
        align: str = "left",
        markdown: bool = False,
    ) -> ui.element:
        """Text at ``x, y`` (its top left; ``w`` wraps it), ``size`` frame pixels high.
        ``markdown=True`` for **bold**, *italic* and `code`."""
        el = ui.markdown(text) if markdown else ui.label(text)
        el.style(f"font-size: {frame_size(size)}; text-align: {align};")
        return self._place(el, x, y, w, None, step, False, f"deck-text {classes}".strip())

    def title(self, text: str, *, y: float = 90, size: float = 68, step: int = 1, classes: str = "") -> ui.element:
        """A title across the slide, centered."""
        return self.text(text, 0, y, FRAME_W, size=size, step=step, classes=f"font-bold {classes}", align="center")

    def logo(self, x: float, y: float, w: float, *, step: int = 1) -> ui.html:
        """The TGZR logo, ``w`` wide (square), with its CSS and its hover animation."""
        from tgzr.libs.nice.branding.tgzr_branding import animate_logos, logo_svg

        el = self._place(ui.html(logo_svg(), sanitize=False).mark("deck-logo"), x, y, w, w, step, True)
        # Its pins blend ("screen") with each other only: never with what is behind the slide.
        el.style("isolation: isolate")
        animate_logos()
        return el

    def image(self, src: str, x: float, y: float, w: float, h: float | None = None, *, step: int = 1) -> ui.image:
        """An image (a URL), ``w`` wide; square unless ``h`` is given."""
        el = ui.image(src).props("fit=contain no-spinner")
        return self._place(el, x, y, w, h if h is not None else w, step, False)

    def art(self, markup: str, *, step: int = 1, classes: str = "") -> ui.html:
        """Free SVG markup over the whole slide (lines, arrows, shapes), in frame
        coordinates; ``<use href="#...">`` needs a symbol's ``dom_id``: prefer :meth:`symbol`."""
        svg = f'<svg viewBox="0 0 {FRAME_W} {FRAME_H}">{markup}</svg>'
        return self._place(ui.html(svg, sanitize=False), 0, 0, FRAME_W, FRAME_H, step, False, classes)


class Deck:
    """One story on a page. ``slide`` is 1-based (the URL's ``?slide=``)."""

    def __init__(self, story: Story, host: DeckHost, *, slide: int = 1) -> None:
        self.story = story
        self.host = host
        self.symbols = SymbolBank.for_story(story.id, story.symbols_dir)
        self.index = min(max(slide, 1), len(story.slides)) - 1
        self.step = 1
        self.presenting = False
        self.blank = False
        self.show_notes = False
        self.listeners: list[Callable[[Deck], Any]] = []  # called after each change
        self.client = ui.context.client
        self.content: ui.element | None = None
        self._build()
        self._show_slide()

    # -- state --------------------------------------------------------------

    @property
    def slide(self) -> Slide:
        return self.story.slides[self.index]

    @property
    def total(self) -> int:
        return len(self.story.slides)

    # -- building -----------------------------------------------------------

    def _build(self) -> None:
        ui.add_css(CSS)
        ui.html(self.symbols.sprite(), sanitize=False).classes("absolute w-0 h-0 overflow-hidden")
        # Classes of this CSS, not Tailwind's: unlayered CSS wins over Tailwind's layers.
        self._root_classes = "deck-root " + ("deck-window" if self.host.fills_window else "deck-page")
        with ui.element("div").classes(self._root_classes).mark("deck") as self.root:
            with ui.element("div").classes("deck-area"):
                with ui.element("div").classes("deck-stage").mark("deck-stage") as self.stage:
                    ui.element("div").classes("deck-zone deck-zone-back").on("click", self.back).mark("deck-zone-back")
                    ui.element("div").classes("deck-zone deck-zone-next").on("click", self.next).mark("deck-zone-next")
                    self.progress = ui.element("div").classes("deck-overlay deck-progress").mark("deck-progress")
                ui.element("div").classes("deck-black").on("click", self.toggle_blank).mark("deck-black")
                with ui.row().classes("deck-overlay deck-controls no-wrap"):
                    self.counter = ui.label("").classes("deck-counter").mark("deck-counter")
                    ui.button(icon="apps", on_click=lambda: ui.navigate.to(self.host.url("/"))).props(
                        "flat round dense"
                    ).classes("deck-hide-presenting").tooltip("All the stories").mark("deck-stories")
                    ui.button(icon="speaker_notes", on_click=self.toggle_notes).props("flat round dense").classes(
                        "deck-hide-presenting"
                    ).tooltip("Notes and outline (N)").mark("deck-notes-button")
                    ui.button(icon="fullscreen", on_click=self.toggle_presenting).props("flat round dense").classes(
                        "deck-hide-presenting"
                    ).tooltip("Present (F), Escape to stop").mark("deck-present")
            with ui.element("div").classes("deck-notes tgzr-drawer").mark("deck-notes"):
                self.notes_title = ui.label("").classes("text-h6")
                self.notes = ui.markdown("").classes("w-full").mark("deck-notes-text")
                ui.separator()
                ui.label("Slides").classes("text-caption opacity-70 pt-2")
                with ui.column().classes("w-full gap-0"):
                    self.outline = [
                        ui.item(f"{i + 1}. {slide.title}", on_click=lambda _e=None, i=i: self.go(i))
                        .props("dense clickable")
                        .classes("rounded-borders w-full")
                        .mark(f"deck-outline-{i + 1}")
                        for i, slide in enumerate(self.story.slides)
                    ]
                ui.label("→ Space PageDown: next · ← PageUp: back · F: present · B: black · N: notes").classes(
                    "text-caption opacity-60 pt-4"
                )
        self.fullscreen = ui.fullscreen(on_value_change=self._fullscreen_changed)
        # Not ignored in buttons (NiceGUI's default): after a click on Present, Space still advances.
        ui.keyboard(self.on_key, ignore=["input", "textarea", "select"])
        ui.run_javascript(IDLE_JS)

    def _show_slide(self) -> None:
        # A new element for each slide: its fade-in animation runs again.
        if self.content is not None:
            self.content.delete()
        with self.stage:
            self.content = ui.element("div").classes("deck-content").mark("deck-content")
        self.content.move(self.stage, target_index=2)  # above the click zones, under the progress bar
        with self.content:
            try:
                self.slide.render(SlideContext(self))
            except Exception as e:  # a broken slide says so, the deck goes on
                log.exception("story %s, slide %d (%s)", self.story.id, self.index + 1, self.slide.title)
                ui.label(f"This slide could not be shown: {e}").classes(
                    "absolute inset-0 m-auto h-fit text-center text-negative"
                ).mark("deck-slide-error")
        self._update()

    def _update(self) -> None:
        reached = " ".join(f"deck-at-{n}" for n in range(2, self.step + 1))
        self.stage.classes(replace=f"deck-stage {reached}".strip())
        root = self._root_classes
        root += " deck-presenting" if self.presenting else ""
        root += " deck-blank" if self.blank else ""
        root += " deck-show-notes" if self.show_notes else ""
        self.root.classes(replace=root)
        self.notes_title.set_text(self.slide.title)
        self.notes.set_content(self.slide.notes or "*No notes for this slide.*")
        for i, item in enumerate(self.outline):
            if i == self.index:
                item.classes("deck-current")
            else:
                item.classes(remove="deck-current")
        self.counter.set_text(f"{self.index + 1} / {self.total}")
        self.progress.style(f"width: {(self.index + 1) / self.total * 100:.2f}%")
        url = self.host.url(f"/{self.story.id}") + f"?slide={self.index + 1}"
        self.client.run_javascript(f"history.replaceState(history.state, '', {json.dumps(url)})")
        for listener in self.listeners:
            listener(self)

    # -- navigation ---------------------------------------------------------

    def go(self, index: int, step: int = 1) -> None:
        """Show slide ``index`` (0-based) at ``step``."""
        index = min(max(index, 0), self.total - 1)
        step = min(max(step, 1), self.story.slides[index].steps)
        if index != self.index:
            self.index, self.step = index, step
            self._show_slide()
        else:
            self.step = step
            self._update()

    def next(self, *_: Any) -> None:
        if self.step < self.slide.steps:
            self.go(self.index, self.step + 1)
        elif self.index < self.total - 1:
            self.go(self.index + 1)

    def back(self, *_: Any) -> None:
        if self.step > 1:
            self.go(self.index, self.step - 1)
        elif self.index > 0:
            self.go(self.index - 1, self.story.slides[self.index - 1].steps)  # the previous slide, all shown

    def first(self) -> None:
        self.go(0)

    def last(self) -> None:
        self.go(self.total - 1, self.story.slides[-1].steps)

    def toggle_notes(self, *_: Any) -> None:
        self.show_notes = not self.show_notes
        self._update()

    def toggle_blank(self, *_: Any) -> None:
        self.blank = not self.blank
        self._update()

    # -- presenting ---------------------------------------------------------

    def toggle_presenting(self, *_: Any) -> None:
        if self.presenting:
            self.stop_presenting()
        else:
            self.start_presenting()

    def start_presenting(self) -> None:
        self.presenting = True
        self.host.set_presenting(True)
        self.fullscreen.enter()
        self._update()

    def stop_presenting(self) -> None:
        self.presenting = False
        self.blank = False
        self.host.set_presenting(False)
        if self.fullscreen.value:
            self.fullscreen.exit()
        self._update()

    def _fullscreen_changed(self, e: Any) -> None:
        if not e.value and self.presenting:  # Escape, or the browser left fullscreen
            self.stop_presenting()

    # -- keys ---------------------------------------------------------------

    def on_key(self, e: KeyEventArguments) -> None:
        if not e.action.keydown or e.modifiers.ctrl or e.modifiers.alt or e.modifiers.meta:
            return
        key = e.key
        name = key.name
        if key.space and e.modifiers.shift:
            self.back()
        elif key.arrow_right or key.page_down or key.space:
            self.next()
        elif key.arrow_left or key.page_up:
            self.back()
        elif name == "Home":
            self.first()
        elif name == "End":
            self.last()
        elif name in ("f", "F"):
            self.toggle_presenting()
        elif name in ("b", "B", "."):
            self.toggle_blank()
        elif name in ("n", "N") and not self.presenting:
            self.toggle_notes()
        elif key.escape and self.presenting:
            self.stop_presenting()
