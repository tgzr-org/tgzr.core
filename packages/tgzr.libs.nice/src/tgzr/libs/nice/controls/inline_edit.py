"""A value edited in place, and the look of a value waiting for its write.

:class:`InlineEdit` shows a value (with its color when it is one of ``choices``); clicked, it
becomes a select of the choices, or a text input when there are none. Choosing a choice, or
Enter in the input, saves; Escape, or leaving the field, cancels. While ``save`` runs, the
value asked for shows dimmed with a spinner and takes no click; refused, the old value comes
back (``save`` tells why: it returns False)::

    async def save(code: str) -> bool:
        ...  # write it, read it back; False when refused (after telling the user)
        return True

    InlineEdit("todo", choices={"todo": ("To do", "grey"), "done": ("Done", "green")}, save=save)

:func:`show_pending` is that waiting look alone, for a value edited some other way (a dialog).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Literal

from nicegui import background_tasks, ui
from tgzr.libs.nice.controls.color_choice import ColorSelect, color_dot

__all__ = ["Choices", "InlineEdit", "show_pending"]

Choices = Mapping[str, tuple[str, str | None]]
"""``{value: (label, color)}``, as :class:`~tgzr.libs.nice.controls.color_choice.ColorSelect`."""

PENDING = "opacity-50 pointer-events-none"
CLICKABLE = "cursor-pointer rounded hover:bg-gray-500/10"


def show_pending(box: ui.element, marker: str = "pending") -> Callable[[], None]:
    """Show ``box`` waiting: dimmed, a small spinner (``marker``) at its end, no clicks. Gives
    the undo (nothing to undo once ``box`` is gone: drawn again meanwhile)."""
    box.classes(add=PENDING)
    with box:
        spinner = ui.spinner(size="1em").mark(marker)

    def undo() -> None:
        if not box.is_deleted:
            box.classes(remove=PENDING)
            spinner.delete()

    return undo


class InlineEdit(ui.row):
    """``value`` shown, edited in place, saved by ``save`` (see the module).

    ``choices``: what the value may be (None: any text); ``fresh_choices``, when given, reads
    them again when an edit starts (the org may take others now). ``marker`` prefixes the
    parts' markers: ``-edit`` (itself, clicked), ``-text``, ``-color``, ``-select``, ``-input``, ``-pending``.
    """

    def __init__(
        self,
        value: str,
        *,
        save: Callable[[str], Awaitable[bool]],
        choices: Choices | None = None,
        fresh_choices: Callable[[], Awaitable[Choices | None]] | None = None,
        empty: str = "—",
        empty_choice: str = "None",
        hint: str = "Click to change",
        marker: str = "inline-edit",
    ) -> None:
        super().__init__()
        self.classes("items-center gap-1 no-wrap min-h-[1.5rem]").mark(f"{marker}-edit")
        self.value = value
        self.choices = choices
        self._save = save
        self._fresh = fresh_choices
        self._empty = empty
        self._empty_choice = empty_choice
        self._hint = hint
        self._marker = marker
        self.state: Literal["shown", "editing", "pending"] = "shown"
        self.on("click", self._clicked)
        self._show(value)

    # -- the states --------------------------------------------------------------------------

    def _show(self, value: str, *, pending: bool = False) -> None:
        self.clear()
        self.classes(remove=f"{CLICKABLE} {PENDING}")
        choice = self.choices.get(value) if self.choices is not None else None
        with self:
            if self.choices is not None:
                color_dot(choice[1] if choice is not None else None).mark(f"{self._marker}-color")
            text = choice[0] if choice is not None and value else (value or self._empty)
            ui.label(text).classes("break-all underline decoration-dotted").mark(f"{self._marker}-text")
            if not pending:
                ui.tooltip(f"{value} ({self._hint.lower()})" if value else self._hint)
        if pending:  # undone by the next _show (cleared, classes removed)
            self.state = "pending"
            show_pending(self, f"{self._marker}-pending")
        else:
            self.state = "shown"
            self.classes(add=CLICKABLE)

    def _clicked(self) -> None:
        # Decided at once: a click queued while the value is written must not open an edit after.
        if self.state != "shown":
            return  # editing (its own clicks) or waiting for the write
        self.state = "editing"
        if self._fresh is not None:
            background_tasks.create(self._edit_fresh(), name="inline edit choices")
        else:
            self._edit()

    async def _edit_fresh(self) -> None:
        assert self._fresh is not None
        self.choices = await self._fresh()
        if not self.is_deleted and self.state == "editing":
            self._edit()

    def _edit(self) -> None:
        self.clear()
        self.classes(remove=CLICKABLE)
        with self:
            if self.choices is not None:
                self._select()
            else:
                self._input()

    def _select(self) -> None:
        assert self.choices is not None
        options: dict[str, tuple[str, str | None]] = {"": (self._empty_choice, None), **self.choices}
        if self.value not in options:  # kept as it is until changed
            options[self.value] = (self.value, None)
        select = ColorSelect(options, value=self.value).props("dense options-dense autofocus")
        select.classes("min-w-40").mark(f"{self._marker}-select")
        select.on_value_change(lambda e: self._chosen(e.value or ""))
        select.on("popup-hide", self._cancel)
        select.on("keydown.escape", self._cancel)
        select.run_method("showPopup")

    def _input(self) -> None:
        entry = ui.input(value=self.value).props("dense autofocus").classes("min-w-40")
        entry.mark(f"{self._marker}-input")
        entry.on("keydown.enter", lambda: self._chosen((entry.value or "").strip()))
        entry.on("keydown.escape", self._cancel)
        entry.on("blur", self._cancel)

    def _cancel(self) -> None:
        if self.state == "editing" and not self.is_deleted:
            self._show(self.value)

    def _chosen(self, value: str) -> None:
        # Pending at once: the select's popup-hide comes right after its choice (no cancel then).
        if self.state != "editing":
            return
        if value == self.value:
            self._show(self.value)
            return
        self._show(value, pending=True)
        background_tasks.create(self._write(value), name="inline edit")

    async def _write(self, value: str) -> None:
        try:
            saved = await self._save(value)
        except BaseException:
            if not self.is_deleted:
                self._show(self.value)
            raise
        if self.is_deleted:  # drawn again by the caller meanwhile: that drawing shows it
            return
        if saved:
            self.value = value
        self._show(self.value)
