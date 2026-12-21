"""The built-in FieldUIs."""

from __future__ import annotations

import datetime as dt
import enum
import json
from dataclasses import dataclass
from typing import Any, Literal, get_args, get_origin

from nicegui import ui
from pydantic import BaseModel

from .field import MISSING, FieldSpec, FieldUI, is_model
from .options import FieldOptions


def _choices(annotation: Any) -> dict[Any, str] | None:
    """{value: label} for an Enum or a Literal, else None."""
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return {member.value: member.name.replace("_", " ").capitalize() for member in annotation}
    if get_origin(annotation) is Literal:
        return {value: str(value) for value in get_args(annotation)}
    return None


def _number_bounds(spec: FieldSpec) -> tuple[float | None, float | None]:
    c = spec.constraints
    return c.get("ge", c.get("gt")), c.get("le", c.get("lt"))


class JsonField(FieldUI):
    """Any value, as JSON (the fallback when no other FieldUI matches)."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        rows: int = 4

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return True

    def build_input(self, value: Any) -> None:
        text = "" if value is None else json.dumps(_jsonable(value), indent=2)
        element = (
            ui.textarea(self.spec.label, value=text, on_change=self.changed)
            .props(f"rows={self.options.rows}")
            .classes("w-full font-mono")
        )
        self.apply_ui(element)

    def get_value(self) -> Any:
        text = super().get_value()
        if text is MISSING or text is None or not text.strip():
            return text if text is MISSING else None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text  # pydantic reports it

    def set_value(self, value: Any) -> None:
        super().set_value("" if value is None else json.dumps(_jsonable(value), indent=2))

    def build_display(self, value: Any) -> None:
        self.apply_ui(
            ui.code(json.dumps(_jsonable(value), indent=2), language="json").classes("w-full"), describe=False
        )

    def format(self, value: Any) -> str:
        return "" if value is None else json.dumps(_jsonable(value))


class StrField(FieldUI):
    """``str``: an input (``max_length`` gives a counter, ``examples`` an autocomplete).

    With ``Options(choices=...)``: a select of those suggestions, where other values can still be typed
    (Enter adds them); clearing it gives "" (or None for an optional field).
    """

    @dataclass(frozen=True)
    class Options(FieldOptions):
        password: bool = False
        placeholder: str | None = None
        choices: tuple[str, ...] = ()

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation is str

    def build_input(self, value: Any) -> None:
        choices = list(getattr(self.options, "choices", ()))
        if choices:
            current = value or None
            options = choices + ([current] if current and current not in choices else [])
            element = ui.select(
                options,
                label=self.spec.label,
                value=current,
                with_input=True,
                new_value_mode="add-unique",
                clearable=True,
                on_change=self.changed,
            ).classes("w-full")
            self.apply_ui(element)
            return
        examples = self.spec.info.examples
        element = ui.input(
            self.spec.label,
            value=value or "",
            placeholder=self.options.placeholder,
            password=self.options.password,
            password_toggle_button=self.options.password,
            autocomplete=[str(e) for e in examples] if examples else None,
            on_change=self.changed,
        ).classes("w-full")
        if "max_length" in self.spec.constraints:
            element.props(f"maxlength={self.spec.constraints['max_length']} counter")
        self.apply_ui(element)

    def get_value(self) -> Any:
        value = super().get_value()
        if value is None and not self.spec.nullable and not self.spec.required:
            return ""  # a cleared select
        return value

    def set_value(self, value: Any) -> None:
        if getattr(self.options, "choices", ()) and isinstance(self.element, ui.select):
            if value and value not in self.element.options:
                self.element.set_options([*self.element.options, value])
            value = value or None
        super().set_value(value)

    def format(self, value: Any) -> str:
        if value and getattr(self.options, "password", False):
            return "••••••"
        return super().format(value)


class TextField(StrField):
    """Multi-line text: select it with ``Annotated[str, TextField.Options(rows=…)]``."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        rows: int = 3
        placeholder: str | None = None

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return False

    def build_input(self, value: Any) -> None:
        element = (
            ui.textarea(
                self.spec.label, value=value or "", placeholder=self.options.placeholder, on_change=self.changed
            )
            .props(f"rows={self.options.rows}")
            .classes("w-full")
        )
        self.apply_ui(element)

    def build_display(self, value: Any) -> None:
        self.apply_ui(ui.label(self.format(value)).style("white-space: pre-wrap"), describe=False)

    def format(self, value: Any) -> str:
        return "" if value is None else str(value)


class NumberField(FieldUI):
    """``int`` and ``float``: a number input, bounded by ``ge``/``gt``/``le``/``lt``."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        step: float | None = None
        precision: int | None = None
        format: str | None = None  # e.g. "%.2f"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation in (int, float)

    def build_input(self, value: Any) -> None:
        low, high = _number_bounds(self.spec)
        precision = self.options.precision
        if precision is None and self.spec.annotation is int:
            precision = 0
        element = ui.number(
            self.spec.label,
            value=value,
            min=low,
            max=high,
            step=self.options.step,
            precision=precision,
            format=self.options.format,
            on_change=self.changed,
        ).classes("w-full")
        self.apply_ui(element)

    def get_value(self) -> Any:
        value = super().get_value()
        if self.spec.annotation is int and isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    def format(self, value: Any) -> str:
        if value is not None and self.options.format:
            return self.options.format % value
        return super().format(value)

    def column(self) -> dict[str, Any]:
        return {**super().column(), "align": "right"}


class SliderField(NumberField):
    """A bounded number as a slider: ``Annotated[int, SliderField.Options(step=…), Field(ge=…, le=…)]``."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        min: float | None = None  # default: the field's ge/gt
        max: float | None = None  # default: the field's le/lt
        step: float = 1.0
        format: str | None = None

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return False

    def build_input(self, value: Any) -> None:
        low, high = _number_bounds(self.spec)
        low = self.options.min if self.options.min is not None else low
        high = self.options.max if self.options.max is not None else high
        if low is None or high is None:
            raise TypeError(
                f"{self.spec.model.__name__}.{self.spec.name}: SliderField needs bounds "
                "(Field(ge=…, le=…) or Options(min=…, max=…))"
            )
        with ui.column().classes("w-full gap-0"):
            label = ui.label().classes("text-caption text-grey-7")
            element = ui.slider(
                min=low,
                max=high,
                step=self.options.step,
                value=value if value is not None else low,
                on_change=self.changed,
            ).props("label")
            label.bind_text_from(element, "value", backward=lambda v: f"{self.spec.label}: {self.format(v)}")
        if self.spec.hint:
            element.tooltip(self.spec.hint)
        self.apply_ui(element, describe=False)


class BoolField(FieldUI):
    """``bool``: a switch (or a checkbox)."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        checkbox: bool = False

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation is bool

    def build_input(self, value: Any) -> None:
        factory = ui.checkbox if self.options.checkbox else ui.switch
        element = factory(self.spec.label, value=bool(value), on_change=self.changed)
        if self.spec.hint:
            element.tooltip(self.spec.hint)
        if self.spec.ui.readonly:
            element.disable()
        self.apply_ui(element, describe=False)

    def set_errors(self, errors: list[tuple[tuple[Any, ...], str]]) -> None:
        if self.element is not None:
            self.element.classes(add="text-negative" if errors else None, remove=None if errors else "text-negative")

    def build_display(self, value: Any) -> None:
        if value is None:
            self.apply_ui(ui.label(""), describe=False)
        else:
            self.apply_ui(ui.icon("check" if value else "close", color="positive" if value else "grey"), describe=False)

    def format(self, value: Any) -> str:
        return "" if value is None else ("yes" if value else "no")


class ChoiceField(FieldUI):
    """``Enum`` and ``Literal``: a select (or a toggle, or radio buttons)."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        style: Literal["select", "toggle", "radio"] = "select"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return _choices(spec.annotation) is not None

    @property
    def choices(self) -> dict[Any, str]:
        return _choices(self.spec.annotation) or {}

    def build_input(self, value: Any) -> None:
        value = value.value if isinstance(value, enum.Enum) else value
        if self.options.style == "select":
            element = ui.select(
                self.choices, label=self.spec.label, value=value, clearable=self.spec.nullable, on_change=self.changed
            ).classes("w-full")
            self.apply_ui(element)
            return
        with ui.column().classes("gap-0"):
            ui.label(self.spec.label).classes("text-caption text-grey-7")
            factory = ui.toggle if self.options.style == "toggle" else ui.radio
            element = factory(self.choices, value=value, on_change=self.changed)
            if self.options.style == "radio":
                element.props("inline")
        self.apply_ui(element, describe=False)

    def set_value(self, value: Any) -> None:
        super().set_value(value.value if isinstance(value, enum.Enum) else value)

    def format(self, value: Any) -> str:
        if value is None:
            return ""
        return self.choices.get(value.value if isinstance(value, enum.Enum) else value, str(value))


class DateField(FieldUI):
    """``date`` and ``datetime``: an input with a calendar (time typed as ``HH:MM`` for a datetime)."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        format: str | None = None  # strftime format for cards and tables

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation in (dt.date, dt.datetime)

    def _text(self, value: Any) -> str:
        if isinstance(value, dt.datetime):
            return value.strftime("%Y-%m-%d %H:%M")
        if isinstance(value, dt.date):
            return value.isoformat()
        return "" if value is None else str(value)

    def build_input(self, value: Any) -> None:
        is_datetime = self.spec.annotation is dt.datetime
        element = ui.input(
            self.spec.label,
            value=self._text(value),
            placeholder="YYYY-MM-DD HH:MM" if is_datetime else "YYYY-MM-DD",
            on_change=self.changed,
        ).classes("w-full")
        with element.add_slot("append"):
            icon = ui.icon("edit_calendar").classes("cursor-pointer")
            with ui.menu() as menu:

                def picked(e: Any) -> None:
                    if not e.value:
                        return
                    time = element.value[10:].strip() if is_datetime and len(element.value or "") > 10 else ""
                    element.value = f"{e.value} {time or '00:00'}" if is_datetime else e.value
                    menu.close()

                ui.date(value=(element.value or "")[:10] or None, on_change=picked)
            icon.on("click", menu.open)
        self.apply_ui(element)

    def get_value(self) -> Any:
        value = super().get_value()
        return None if value == "" else value  # an optional date left empty

    def set_value(self, value: Any) -> None:
        super().set_value(self._text(value))

    def format(self, value: Any) -> str:
        if isinstance(value, dt.date) and self.options.format:
            return value.strftime(self.options.format)
        return self._text(value)


class ListField(FieldUI):
    """``list``/``set``/``tuple`` of str, numbers, Enum or Literal: a multiple select (chips in cards)."""

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        if spec.origin not in (list, set, tuple, frozenset) or not spec.args:
            return False
        item = spec.args[0]
        if spec.origin is tuple and not (len(spec.args) == 2 and spec.args[1] is Ellipsis):
            return False
        return item in (str, int, float) or _choices(item) is not None

    def build_input(self, value: Any) -> None:
        item = self.spec.args[0]
        choices = _choices(item)
        values = [v.value if isinstance(v, enum.Enum) else v for v in (value or [])]
        options: list[Any] | dict[Any, str] = choices if choices is not None else list(values)
        element = (
            ui.select(
                options,
                label=self.spec.label,
                value=values,
                multiple=True,
                with_input=choices is None,
                new_value_mode="add-unique" if choices is None else None,
                on_change=self.changed,
            )
            .props("use-chips")
            .classes("w-full")
        )
        self.apply_ui(element)

    def get_value(self) -> Any:
        value = super().get_value()
        return list(value or [])

    def set_value(self, value: Any) -> None:
        super().set_value([v.value if isinstance(v, enum.Enum) else v for v in (value or [])])

    def build_display(self, value: Any) -> None:
        with ui.row().classes("gap-1") as row:
            for item in value or []:
                ui.chip(self._item(item)).props("dense")
        self.apply_ui(row, describe=False)

    def _item(self, item: Any) -> str:
        choices = _choices(self.spec.args[0]) or {}
        return choices.get(item.value if isinstance(item, enum.Enum) else item, str(item))

    def format(self, value: Any) -> str:
        return ", ".join(self._item(item) for item in value or [])


class ModelField(FieldUI):
    """A nested model: a nested form / card. ``X | None`` adds Create / Remove buttons."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        collapsed: bool = False  # in forms, inside a closed expansion
        summary: str | None = None  # for tables: a field name, or a format string like "{name} ({kind})"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return is_model(spec.annotation)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.form: Any = None  # the nested PydanticForm, when shown
        self._value: Any = None  # the value when not shown inline (None, or set through a dialog)
        self._body: Any = None

    @property
    def model(self) -> type[BaseModel]:
        return self.spec.annotation

    def _too_deep(self) -> bool:
        from .views import MAX_DEPTH

        return self.depth + 1 > MAX_DEPTH

    def build_input(self, value: Any) -> None:
        if self.options.collapsed:
            container = ui.expansion(self.spec.label, icon="account_tree").classes("w-full").props("dense")
            with container:
                self._body = ui.column().classes("w-full gap-1")
                self._error = ui.label().classes("text-negative text-caption")
        else:
            with ui.card().props("flat bordered").classes("w-full q-pa-sm") as container:
                ui.label(self.spec.label).classes("text-subtitle2")
                if self.spec.hint:
                    ui.label(self.spec.hint).classes("text-caption text-grey-7")
                self._body = ui.column().classes("w-full gap-1")
                self._error = ui.label().classes("text-negative text-caption")
        self._error.set_visibility(False)
        self.apply_ui(container, describe=False)
        self._show(value)

    def _show(self, value: Any) -> None:
        """Show ``value``: None (with Create when nullable), an instance, or the model class (its defaults)."""
        from .views import PydanticForm

        self._body.clear()
        self.form = None
        self._value = None if isinstance(value, type) else value
        with self._body:
            if value is None and self.spec.nullable:
                ui.label("None").classes("text-grey")
                ui.button("Create", icon="add", on_click=self._create).props("flat dense")
                return
            if self._too_deep():
                ui.button(f"Edit {self.model.__name__}…", on_click=self._edit_in_dialog).props("flat dense")
            else:
                self.form = PydanticForm(
                    value if value is not None else self.model,
                    factory=self.factory,
                    show_submit=False,
                    on_change=lambda _: self.changed(),
                    depth=self.depth + 1,
                )
            if self.spec.nullable:
                ui.button("Remove", icon="delete", on_click=self._remove).props("flat dense color=negative")

    def _create(self) -> None:
        self._show(self.model)  # a form starting from the model's defaults
        self.changed()

    def _remove(self) -> None:
        self._show(None)
        self.changed()

    async def _edit_in_dialog(self) -> None:
        from .views import PydanticDialog

        dialog = PydanticDialog(self._value or self.model, factory=self.factory)
        result = await dialog
        dialog.delete()
        if result is not None:
            self._value = result
            self.changed()

    def get_value(self) -> Any:
        if self.form is not None:
            return self.form.data
        if isinstance(self._value, BaseModel):
            return self._value.model_dump()
        return self._value

    def set_value(self, value: Any) -> None:
        self._show(value)

    def set_errors(self, errors: list[tuple[tuple[Any, ...], str]]) -> None:
        if self.form is not None:
            self.form.set_errors([(loc, msg) for loc, msg in errors if loc])
            here = [msg for loc, msg in errors if not loc]
        else:
            here = [f"{'.'.join(map(str, loc))}: {msg}" if loc else msg for loc, msg in errors]
        self._error.text = "; ".join(here)
        self._error.set_visibility(bool(here))

    def build_display(self, value: Any) -> None:
        from .views import PydanticCard

        if value is None:
            self.apply_ui(ui.label(""), describe=False)
        elif self._too_deep():
            self.apply_ui(ui.label(self.format(value)), describe=False)
        else:
            card = PydanticCard(value, factory=self.factory, depth=self.depth + 1)
            self.apply_ui(card.props("flat bordered").classes("w-full q-pa-sm"), describe=False)

    def format(self, value: Any) -> str:
        if value is None:
            return ""
        summary = self.options.summary
        if summary and "{" in summary:
            return summary.format_map({name: getattr(value, name) for name in type(value).model_fields})
        if summary:
            return str(getattr(value, summary))
        for name, info in type(value).model_fields.items():  # the first str field, else the class name
            if info.annotation is str and getattr(value, name):
                return str(getattr(value, name))
        return type(value).__name__


class ModelListField(FieldUI):
    """``list[SomeModel]``: a table; in forms, with Add / Edit / Delete through a dialog."""

    @dataclass(frozen=True)
    class Options(FieldOptions):
        columns: tuple[str, ...] | None = None  # the fields shown as columns (default: all)

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.origin is list and len(spec.args) == 1 and is_model(spec.args[0])

    @property
    def item_model(self) -> type[BaseModel]:
        return self.spec.args[0]

    def _table(self, items: list[Any], **kwargs: Any) -> Any:
        from .views import PydanticTable

        return PydanticTable(
            items, self.item_model, factory=self.factory, fields=self.options.columns, depth=self.depth + 1, **kwargs
        )

    def build_input(self, value: Any) -> None:
        self._items: list[Any] = [
            item if isinstance(item, BaseModel) else self.item_model.model_validate(item) for item in (value or [])
        ]
        with ui.card().props("flat bordered").classes("w-full q-pa-sm gap-1") as container:
            with ui.row().classes("w-full items-center"):
                ui.label(self.spec.label).classes("text-subtitle2")
                ui.space()
                ui.button("Add", icon="add", on_click=self._add).props("flat dense")
                self._edit_button = ui.button("Edit", icon="edit", on_click=self._edit).props("flat dense")
                self._delete_button = ui.button("Delete", icon="delete", on_click=self._delete).props(
                    "flat dense color=negative"
                )
            if self.spec.hint:
                ui.label(self.spec.hint).classes("text-caption text-grey-7")
            self.table = self._table(
                self._items,
                selection="single",
                on_select=lambda _: self._update_buttons(),
                on_row_click=self._edit_item,
            ).props("flat dense")
            self._error = ui.label().classes("text-negative text-caption")
            self._error.set_visibility(False)
        self.apply_ui(container, describe=False)
        self._update_buttons()

    def _update_buttons(self) -> None:
        selected = bool(self.table.selected)
        readonly = self.spec.ui.readonly
        self._edit_button.set_enabled(selected and not readonly)
        self._delete_button.set_enabled(selected and not readonly)

    async def _add(self) -> None:
        from .views import PydanticDialog

        dialog = PydanticDialog(self.item_model, factory=self.factory, title=f"New {self.item_model.__name__}")
        result = await dialog
        dialog.delete()
        if result is not None:
            self._items.append(result)
            self._refresh()

    async def _edit(self) -> None:
        if self.table.selected_models:
            await self._edit_item(self.table.selected_models[0])

    async def _edit_item(self, item: Any) -> None:
        from .views import PydanticDialog

        readonly = self.spec.ui.readonly
        dialog = PydanticDialog(item, factory=self.factory, mode="card" if readonly else "form")
        result = await dialog
        dialog.delete()
        if result is not None and not readonly:
            index = next(i for i, existing in enumerate(self._items) if existing is item)
            self._items[index] = result
            self._refresh()

    def _delete(self) -> None:
        for item in self.table.selected_models:
            self._items = [existing for existing in self._items if existing is not item]
        self._refresh()

    def _refresh(self) -> None:
        self.table.models = self._items
        self._update_buttons()
        self.changed()

    def get_value(self) -> Any:
        return [item.model_dump() for item in self._items]

    def set_value(self, value: Any) -> None:
        self._items = [
            item if isinstance(item, BaseModel) else self.item_model.model_validate(item) for item in (value or [])
        ]
        self._refresh()

    def set_errors(self, errors: list[tuple[tuple[Any, ...], str]]) -> None:
        messages = []
        for loc, msg in errors:
            if loc and isinstance(loc[0], int):
                rest = ".".join(map(str, loc[1:]))
                messages.append(f"item {loc[0] + 1}{' ' + rest if rest else ''}: {msg}")
            else:
                messages.append(msg)
        self._error.text = "; ".join(messages)
        self._error.set_visibility(bool(messages))

    def build_display(self, value: Any) -> None:
        self.apply_ui(self._table(list(value or [])).props("flat dense"), describe=False)

    def format(self, value: Any) -> str:
        count = len(value or [])
        return f"{count} item{'s' if count != 1 else ''}"


class ColorField(StrField):
    """A CSS color string: a color picker in forms, a swatch in cards and tables.

    Select it with ``Annotated[str, ColorField.Options()]``, or with ``"format": "color"`` in the
    field's JSON Schema (``Field(json_schema_extra={"format": "color"})``): a model built from a
    schema (``tgzr.edge.nice_client.schema_model``) keeps it. Pair it with a ``pattern`` to
    restrict the format.
    """

    @dataclass(frozen=True)
    class Options(FieldOptions):
        swatch_size: str = "1rem"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        return spec.annotation is str and spec.schema_extra.get("format") == "color"

    def build_input(self, value: Any) -> None:
        element = ui.color_input(self.spec.label, value=value or "", preview=True, on_change=self.changed).classes(
            "w-full"
        )
        self.apply_ui(element)

    def build_display(self, value: Any) -> None:
        with ui.row().classes("items-center gap-2 no-wrap") as row:
            if value:
                size = self.options.swatch_size
                ui.element().style(
                    f"width: {size}; height: {size}; border-radius: 3px; background: {value}; "
                    "border: 1px solid rgba(128, 128, 128, 0.5)"
                )
            ui.label(value or "")
        self.apply_ui(row, describe=False)


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    try:
        json.dumps(value)
        return value
    except TypeError:
        from pydantic import TypeAdapter

        return TypeAdapter(Any).dump_python(value, mode="json")


# registration order: the last ones are tried first
BUILTIN_FIELD_UIS: tuple[type[FieldUI], ...] = (
    JsonField,
    StrField,
    NumberField,
    BoolField,
    ChoiceField,
    DateField,
    ListField,
    ModelField,
    ModelListField,
    ColorField,  # after StrField: tried first
)
