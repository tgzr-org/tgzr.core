"""Field options given in ``typing.Annotated``: ``UI`` for every field, ``<FieldUI>.Options`` per FieldUI."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

View = Literal["card", "form", "table"]
VIEWS: tuple[View, ...] = ("card", "form", "table")


@dataclass(frozen=True)
class UI:
    """Options understood by every FieldUI: ``Annotated[str, UI(label="Shot code")]``.

    :param label: the field label (default: the pydantic ``title``, else the humanized field name)
    :param hint: help text under the input / as a tooltip (default: the pydantic ``description``)
    :param hidden: ``True`` to hide the field everywhere, or the views to hide it from, e.g. ``("table",)``
    :param readonly: show the value in forms without letting the user change it
    :param order: sort key among the model's fields (default: declaration order; unset counts as 0)
    :param classes: CSS classes for the field's main element
    :param props: Quasar props for the field's main element
    :param style: CSS style for the field's main element
    """

    label: str | None = None
    hint: str | None = None
    hidden: bool | tuple[View, ...] = False
    readonly: bool = False
    order: int | None = None
    classes: str | None = None
    props: str | None = None
    style: str | None = None

    def merge(self, other: UI) -> UI:
        """These options updated with the ones ``other`` sets (not left to their default)."""
        changes = {
            f.name: getattr(other, f.name) for f in dataclasses.fields(other) if getattr(other, f.name) != f.default
        }
        return dataclasses.replace(self, **changes)

    def is_hidden(self, view: View) -> bool:
        return self.hidden is True or (isinstance(self.hidden, tuple) and view in self.hidden)


@dataclass(frozen=True)
class FieldOptions:
    """Base of every ``FieldUI.Options``.

    Putting a FieldUI's ``Options(...)`` in a field's ``Annotated`` metadata selects that FieldUI for
    the field (registered or not) and configures it.
    """

    __field_ui__: ClassVar[Any] = None  # the FieldUI class these options belong to (set by FieldUI)
