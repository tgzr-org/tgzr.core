"""Mentions (V3-D45): people, groups and entities named in a text, and picked in a field.

A mention is stored in the text as a token, ``@[Zoe](member:<id>)``, ``@[layout](group:layout)``
or ``#[PX / T1](entity:<id>)``: the label is what users read, the id what apps use.

* :class:`MentionInput`: a text area. Typing ``@`` suggests people and groups, ``@<group>:`` that
  group's members, ``#`` entities; a choice shows as ``@Zoe`` in the text and is stored as a
  token (:attr:`MentionInput.text`).
* :class:`MentionPicker`: a chip field of mentions only (recipients, an entity).
* :func:`render_mentions`: a text with tokens as markdown, sanitized (it may come from someone
  else), each mention a chip; ``on_click`` gets the id.
* :func:`mentions`, :func:`to_display`: parse a text's tokens.

Suggestions come from an async ``suggest(trigger, text, group) -> list[Suggestion]``: ``trigger``
is ``"people"`` (members and groups; ``group`` set after ``@<group>:``) or ``"entities"``. The
TGZR client gives a ready one over the org (``tgzr.edge.nice_client.mentions.org_suggest``).
"""

from __future__ import annotations

import html
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from nicegui import ui

__all__ = [
    "MentionInput",
    "MentionPicker",
    "Suggest",
    "Suggestion",
    "mentions",
    "render_mentions",
    "to_display",
    "token",
]

Kind = Literal["member", "group", "entity"]
Trigger = Literal["people", "entities"]

TOKEN_RE = re.compile(r"([@#])\[([^\]\n]+)\]\(((member|group|entity):[^)\s]+)\)")
# The word being typed before the caret: "@zo", "@layout:ze", "#px".
_TYPING_RE = re.compile(r"(?:^|(?<=\s))([@#])([^\s@#]*)$")
_CARET_JS = "(e) => emit({value: e.target.value, caret: e.target.selectionStart})"
_CLICK_JS = "(e) => { const m = e.target.closest('[data-mention]'); if (m) emit(m.dataset.mention); }"

CSS = """
.tgzr-mention { display: inline-block; padding: 0 0.4em; border-radius: 0.8em; cursor: pointer;
  background: color-mix(in srgb, var(--q-primary) 18%, transparent); white-space: nowrap; }
"""


@dataclass(frozen=True)
class Suggestion:
    kind: Kind
    id: str  # "member:<id>", "group:<name>", "entity:<id>"
    label: str  # what the text shows: a name, a group, an entity's path
    detail: str = ""  # a second line in the list (an entity's type...)
    icon: str = ""
    dot: str = ""  # a CSS color: a dot on the icon (someone's presence...)
    dot_text: str = ""  # what the dot means (its tooltip)


Suggest = Callable[[Trigger, str, str | None], Awaitable[list[Suggestion]]]


def _prefix(kind: str) -> str:
    return "#" if kind == "entity" else "@"


def token(s: Suggestion) -> str:
    """How a mention is stored: ``@[Zoe](member:<id>)``."""
    label = s.label.replace("]", ")").replace("\n", " ")
    return f"{_prefix(s.kind)}[{label}]({s.id})"


def mentions(text: str) -> list[tuple[Kind, str, str]]:
    """``(kind, id, label)`` of each token in ``text``, in order (duplicates kept)."""
    return [(m.group(4), m.group(3), m.group(2)) for m in TOKEN_RE.finditer(text or "")]  # type: ignore[misc]


def to_display(text: str) -> str:
    """``text`` as users read it: each token becomes ``@Zoe`` / ``#PX / T1``."""
    return TOKEN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}", text or "")


def _ensure_css() -> None:
    client = ui.context.client
    if not getattr(client, "_tgzr_mentions_css", False):
        ui.add_css(CSS)
        client._tgzr_mentions_css = True  # type: ignore[attr-defined]


def render_mentions(text: str, on_click: Callable[[str], Any] | None = None) -> ui.markdown:
    """``text`` as sanitized markdown (someone else may have written it), each mention a chip;
    ``on_click(id)`` when one is clicked (open the entity, the member...)."""
    _ensure_css()

    def chip(m: re.Match[str]) -> str:
        return (
            f'<span class="tgzr-mention" data-mention="{html.escape(m.group(3))}">'
            f"{html.escape(m.group(1) + m.group(2))}</span>"
        )

    element = ui.markdown(TOKEN_RE.sub(chip, text or ""))  # sanitize=True: NiceGUI's default
    if on_click is not None:
        element.on("click", lambda e: on_click(str(e.args)) if e.args else None, js_handler=_CLICK_JS)
    return element


class MentionInput(ui.element):
    """A text area with mentions. :attr:`text` is the text with tokens; the area shows ``@Zoe``.

    :param suggest: ``async (trigger, text, group) -> list[Suggestion]``
    :param value: a text with tokens (shown with names)
    :param triggers: which of ``"@"`` (people and groups) and ``"#"`` (entities) work here
    :param on_change: called with :attr:`text` after each change
    """

    def __init__(
        self,
        suggest: Suggest,
        *,
        label: str | None = None,
        value: str = "",
        placeholder: str | None = None,
        triggers: str = "@#",
        on_change: Callable[[str], Any] | None = None,
        limit: int = 50,
    ) -> None:
        super().__init__("div")
        _ensure_css()
        self.classes("w-full")
        self.suggest = suggest
        self.triggers = triggers
        self.limit = limit
        self._on_change = on_change
        self._inserted: dict[str, str] = {}  # what the area shows -> the token
        self._typing: tuple[int, int, Trigger, str, str | None] | None = None  # start, caret, trigger...
        with self:
            self.area = ui.textarea(label, placeholder=placeholder, value=self._load(value)).classes("w-full")
            with self.area:
                self.menu = ui.menu().props("no-parent-event no-focus").mark("mention-menu")
                with self.menu:
                    self.list = ui.list().props("dense")
        self.area.on("keyup", self._typed, js_handler=_CARET_JS)
        self.area.on("click", self._typed, js_handler=_CARET_JS)
        self.area.on_value_change(lambda _e: self._changed())

    # -- the value ---------------------------------------------------------------------------

    def _load(self, text: str) -> str:
        for kind, id_, label in mentions(text):
            self._inserted[f"{_prefix(kind)}{label}"] = f"{_prefix(kind)}[{label}]({id_})"
        return to_display(text)

    @property
    def text(self) -> str:
        """The text with its mentions as tokens (what to store)."""
        out = self.area.value or ""
        for shown in sorted(self._inserted, key=len, reverse=True):  # "@Zoe Doe" before "@Zoe"
            out = re.sub(rf"(?<![\w@#]){re.escape(shown)}(?!\w)", lambda _m, s=shown: self._inserted[s], out)
        return out

    def set_text(self, text: str) -> None:
        self._inserted.clear()
        self.area.value = self._load(text)

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change(self.text)

    # -- suggestions -------------------------------------------------------------------------

    async def _typed(self, e: Any) -> None:
        args = e.args if isinstance(e.args, dict) else {}
        value, caret = str(args.get("value", self.area.value or "")), int(args.get("caret", 0) or 0)
        m = _TYPING_RE.search(value[:caret])
        if not m or m.group(1) not in self.triggers:
            self._typing = None
            self.menu.close()
            return
        word, group = m.group(2), None
        trigger: Trigger = "entities" if m.group(1) == "#" else "people"
        if trigger == "people" and ":" in word:
            group, word = word.split(":", 1)
        self._typing = (m.start(1), caret, trigger, word, group)
        await self.show(trigger, word, group)

    async def show(self, trigger: Trigger, text: str, group: str | None = None) -> list[Suggestion]:
        """Fill the menu with the suggestions for ``text`` (opened when there are some)."""
        found = (await self.suggest(trigger, text, group))[: self.limit]
        self.list.clear()
        with self.list:
            for s in found:
                with ui.item(on_click=lambda _e=None, s=s: self.choose(s)).props("clickable").mark(f"mention-{s.id}"):
                    if s.icon:
                        with ui.item_section().props("avatar"):
                            with ui.element("span").classes("relative inline-flex"):
                                ui.icon(s.icon)
                                if s.dot:
                                    dot = ui.element("span").mark(f"mention-dot-{s.id}")
                                    dot.classes("absolute -bottom-0.5 -right-1.5 w-2 h-2 rounded-full")
                                    dot.style(f"background: {s.dot}")
                                    if s.dot_text:
                                        dot.tooltip(s.dot_text)
                    with ui.item_section():
                        ui.item_label(s.label)
                        if s.detail:
                            ui.item_label(s.detail).props("caption")
        if found:
            self.menu.open()
        else:
            self.menu.close()
        return found

    def choose(self, s: Suggestion) -> None:
        """Replace the word being typed with the mention (``@Zoe``), stored as a token."""
        value = self.area.value or ""
        start, caret = (self._typing[0], self._typing[1]) if self._typing else (len(value), len(value))
        shown = f"{_prefix(s.kind)}{s.label}"
        self._inserted[shown] = token(s)
        new = value[:start] + shown + " " + value[caret:]
        self.area.value = new
        self._typing = None
        self.menu.close()
        pos = start + len(shown) + 1
        self.area.run_method("focus")
        self.client.run_javascript(
            f"const t = getHtmlElement({self.area.id})?.querySelector('textarea');"
            f" if (t) t.setSelectionRange({pos}, {pos});"
        )


class MentionPicker(ui.select):
    """Mentions picked as chips (no free text): recipients, an entity.

    :param suggest: ``async (trigger, text, group) -> list[Suggestion]``
    :param trigger: ``"people"`` (members and groups) or ``"entities"``
    :param kinds: the kinds kept (e.g. ``{"member"}``: members only)
    :param value: the suggestions already picked
    :param clearable: a clear button (x) empties the field
    """

    def __init__(
        self,
        suggest: Suggest,
        *,
        trigger: Trigger = "people",
        kinds: Iterable[Kind] | None = None,
        label: str | None = None,
        value: Iterable[Suggestion] = (),
        multiple: bool = True,
        clearable: bool = False,
        on_change: Callable[[list[Suggestion]], Any] | None = None,
    ) -> None:
        picked = list(value)
        self._known: dict[str, Suggestion] = {s.id: s for s in picked}
        super().__init__(
            {s.id: s.label for s in picked},
            label=label,
            value=[s.id for s in picked] if multiple else (picked[0].id if picked else None),
            multiple=multiple,
            with_input=True,
            clearable=clearable,
            on_change=(lambda _e: on_change(self.picked)) if on_change is not None else None,
        )
        _ensure_css()
        self.suggest = suggest
        self.trigger = trigger
        self.kinds = set(kinds) if kinds is not None else None
        self.props("use-chips input-debounce=250")
        self.on("input-value", self._search)

    @property
    def picked(self) -> list[Suggestion]:
        ids = self.value if isinstance(self.value, list) else ([self.value] if self.value else [])
        return [self._known[i] for i in ids if i in self._known]

    async def _search(self, e: Any) -> None:
        await self.search(str(e.args or ""))

    async def search(self, text: str) -> list[Suggestion]:
        """Offer the suggestions for ``text`` (the picked ones stay)."""
        found = [s for s in await self.suggest(self.trigger, text, None) if self.kinds is None or s.kind in self.kinds]
        for s in found:
            self._known[s.id] = s
        keep = {s.id: s.label for s in self.picked}
        self.set_options({**keep, **{s.id: s.label for s in found}}, value=self.value)
        return found
