"""Views generated from a pydantic model: PydanticCard, PydanticForm, PydanticTable and PydanticDialog."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable
from typing import Any, Generic, Literal, TypeVar

from nicegui import ui
from nicegui.events import GenericEventArguments
from pydantic import BaseModel, ValidationError

from .factory import FieldFactory
from .field import MISSING, FieldSpec, FieldUI

M = TypeVar("M", bound=BaseModel)

MAX_DEPTH = 5  # nested models deeper than this open in a dialog instead of inline

ErrorList = list[tuple[tuple[Any, ...], str]]


def _model_class(model: type[M] | M) -> type[M]:
    cls = model if isinstance(model, type) else type(model)
    if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
        raise TypeError(f"{model!r} is not a pydantic model or model class")
    return cls  # type: ignore[return-value]


def _route_errors(error: ValidationError) -> tuple[dict[str, ErrorList], list[str]]:
    """Group a ValidationError by top-level field: {field: [(rest of loc, message)]}, and model-level messages."""
    by_field: dict[str, ErrorList] = {}
    general: list[str] = []
    for item in error.errors():
        loc = tuple(item["loc"])
        if loc and isinstance(loc[0], str):
            by_field.setdefault(loc[0], []).append((loc[1:], item["msg"]))
        else:
            general.append(item["msg"])
    return by_field, general


class PydanticCard(ui.card, Generic[M]):
    """A read-only card showing a model instance: one label/value row per field.

    :param value: the model instance to show
    :param factory: the FieldFactory (default: ``FieldFactory.default()``)
    :param title: a title shown on top (default: none)
    :param fields: the fields to show, in this order (default: all)
    :param exclude: fields not to show
    """

    def __init__(
        self,
        value: M,
        *,
        factory: FieldFactory | None = None,
        title: str | None = None,
        fields: Iterable[str] | None = None,
        exclude: Iterable[str] = (),
        depth: int = 0,
    ) -> None:
        super().__init__()
        self.factory = factory or FieldFactory.default()
        self.title = title
        self._fields = list(fields) if fields is not None else None
        self._exclude = list(exclude)
        self._depth = depth
        self._value = value
        _model_class(value)
        self._build()

    @property
    def value(self) -> M:
        return self._value

    @value.setter
    def value(self, value: M) -> None:
        self._value = value
        self.clear()
        self._build()

    def _build(self) -> None:
        specs = self.factory.specs(type(self._value), "card", fields=self._fields, exclude=self._exclude)
        with self:
            if self.title:
                ui.label(self.title).classes("text-h6")
            with ui.grid(columns="auto 1fr").classes("w-full items-start gap-x-4 gap-y-1"):
                for spec in specs:
                    ui.label(spec.label).classes("text-grey-7")
                    with ui.column().classes("gap-0 min-w-0"):
                        field_ui = self.factory.create(spec, "card", depth=self._depth)
                        field_ui.build_display(getattr(self._value, spec.name))


class PydanticForm(ui.column, Generic[M]):
    """A form editing a model: one input per field, validated with the model.

    The form never changes the instance it was given: ``validate()`` and Submit give a new model.

    :param model: a model class (the form starts from the defaults) or an instance (it starts from its values)
    :param factory: the FieldFactory (default: ``FieldFactory.default()``)
    :param on_submit: called with the validated model when Submit is clicked and the data is valid
    :param on_change: called with the form when the user changes a value
    :param submit_label: the text of the Submit button
    :param show_submit: whether to show the Submit button (``False`` for nested forms and dialogs)
    :param fields: the fields to show, in this order (default: all); the others keep their value
    :param exclude: fields not to show; they keep their value
    """

    def __init__(
        self,
        model: type[M] | M,
        *,
        factory: FieldFactory | None = None,
        on_submit: Callable[[M], Any] | None = None,
        on_change: Callable[[PydanticForm[M]], Any] | None = None,
        submit_label: str = "Save",
        show_submit: bool = True,
        fields: Iterable[str] | None = None,
        exclude: Iterable[str] = (),
        depth: int = 0,
    ) -> None:
        super().__init__()
        self.classes("w-full gap-2")
        self.factory = factory or FieldFactory.default()
        self.model: type[M] = _model_class(model)
        self.instance: M | None = None if isinstance(model, type) else model
        self.value: M | None = self.instance
        self._on_submit = on_submit
        self._on_change = on_change
        self._depth = depth
        self._field_uis: dict[str, FieldUI] = {}
        specs = self.factory.specs(self.model, "form", fields=fields, exclude=exclude)
        shown = {s.name for s in specs}
        self._kept: dict[str, Any] = {}  # values of the fields not shown
        for spec in self.factory.specs(self.model):
            if spec.name not in shown:
                if self.instance is not None:
                    self._kept[spec.name] = getattr(self.instance, spec.name)
                elif not spec.required:
                    self._kept[spec.name] = spec.default
        with self:
            for spec in specs:
                field_ui = self.factory.create(spec, "form", self._changed, depth=depth)
                field_ui.build_input(self._initial(spec))
                self._field_uis[spec.name] = field_ui
            self._banner = ui.label().classes("text-negative")
            self._banner.set_visibility(False)
            if show_submit:
                with ui.row():
                    ui.button(submit_label, icon="check", on_click=self.submit)

    def _initial(self, spec: FieldSpec) -> Any:
        if self.instance is not None:
            return getattr(self.instance, spec.name)
        return spec.default

    @property
    def field_uis(self) -> dict[str, FieldUI]:
        """The FieldUI of each shown field, by field name."""
        return dict(self._field_uis)

    @property
    def data(self) -> dict[str, Any]:
        """The current raw values (not validated), the fields not shown included; empty required fields left out."""
        values = {name: f.get_value() for name, f in self._field_uis.items()}
        return {**self._kept, **{name: v for name, v in values.items() if v is not MISSING}}

    def validate(self) -> M | None:
        """Validate the current values: the new model, or ``None`` with the errors shown on the fields."""
        try:
            model = self.model.model_validate(self.data)
        except ValidationError as e:
            self.set_errors(e)
            return None
        self.set_errors(None)
        self.value = model
        return model

    def set_errors(self, errors: ValidationError | ErrorList | None) -> None:
        """Show errors on their fields; ``None`` clears them. A list holds (loc, message) pairs."""
        if errors is None:
            by_field, general = {}, []
        elif isinstance(errors, ValidationError):
            by_field, general = _route_errors(errors)
        else:
            by_field, general = {}, []
            for loc, message in errors:
                if loc and loc[0] in self._field_uis:
                    by_field.setdefault(loc[0], []).append((tuple(loc[1:]), message))
                else:
                    general.append(f"{'.'.join(map(str, loc))}: {message}" if loc else message)
        for name, field_ui in self._field_uis.items():
            field_ui.set_errors(by_field.get(name, []))
        general += [
            f"{name}: {msg}" for name, errs in by_field.items() if name not in self._field_uis for _, msg in errs
        ]
        self._banner.text = "; ".join(general)
        self._banner.set_visibility(bool(general))

    def reset(self) -> None:
        """Put back the initial values and clear the errors."""
        for _name, field_ui in self._field_uis.items():
            field_ui.set_value(self._initial(field_ui.spec))
        self.set_errors(None)

    async def submit(self) -> M | None:
        """Validate, then call ``on_submit`` with the model. Returns the model, or ``None`` if invalid."""
        model = self.validate()
        if model is not None and self._on_submit is not None:
            result = self._on_submit(model)
            if inspect.isawaitable(result):
                await result
        return model

    def _changed(self) -> None:
        if self._on_change is not None:
            self._on_change(self)


class PydanticTable(ui.table, Generic[M]):
    """A table of model instances: one column per field, one row per instance.

    :param rows: the model instances
    :param model: the model class (default: the class of the first row; needed when ``rows`` is empty)
    :param factory: the FieldFactory (default: ``FieldFactory.default()``)
    :param selection: "single" or "multiple" to let the user select rows (see ``selected_models``)
    :param on_select: called with the selected models when the selection changes
    :param on_row_click: called with the model of a clicked row
    :param fields: the columns to show, in this order (default: all)
    :param exclude: fields not to show
    """

    def __init__(
        self,
        rows: list[M],
        model: type[M] | None = None,
        *,
        factory: FieldFactory | None = None,
        selection: Literal["single", "multiple"] | None = None,
        on_select: Callable[[list[M]], Any] | None = None,
        on_row_click: Callable[[M], Any] | None = None,
        fields: Iterable[str] | None = None,
        exclude: Iterable[str] = (),
        depth: int = 0,
    ) -> None:
        if model is None:
            if not rows:
                raise TypeError("PydanticTable needs `model` when `rows` is empty")
            model = type(rows[0])
        self.model: type[M] = _model_class(model)
        self.factory = factory or FieldFactory.default()
        specs = self.factory.specs(self.model, "table", fields=fields, exclude=exclude)
        self._columns_uis = [self.factory.create(spec, "table", depth=depth) for spec in specs]
        self._models: list[M] = list(rows)
        super().__init__(
            columns=[f.column() for f in self._columns_uis],
            rows=self._rows(),
            row_key="_index",
            selection=selection,
            on_select=(lambda _: on_select(self.selected_models)) if on_select else None,
        )
        self.classes("w-full")
        if on_row_click is not None:

            def clicked(e: GenericEventArguments) -> Any:
                return on_row_click(self._models[e.args[1]["_index"]])

            self.on("rowClick", clicked)

    def _rows(self) -> list[dict[str, Any]]:
        return [
            {"_index": i, **{f.spec.name: f.cell(getattr(m, f.spec.name)) for f in self._columns_uis}}
            for i, m in enumerate(self._models)
        ]

    @property
    def models(self) -> list[M]:
        """The model instances shown (setting it refreshes the table and clears the selection)."""
        return list(self._models)

    @models.setter
    def models(self, models: list[M]) -> None:
        self._models = list(models)
        self.selected = []
        self.rows = self._rows()

    @property
    def selected_models(self) -> list[M]:
        return [self._models[row["_index"]] for row in self.selected]


class PydanticDialog(ui.dialog, Generic[M]):
    """A dialog with a form (or a card) for a model. Await it for the result::

        dialog = PydanticDialog(Shot)                # or PydanticDialog(shot) to edit a copy of shot
        shot = await dialog                          # the validated model, or None if cancelled
        dialog.delete()                              # unless you want to show it again

    ``mode="card"`` just shows an instance (the result is always None).

    :param model: a model class or instance
    :param factory: the FieldFactory (default: ``FieldFactory.default()``)
    :param mode: "form" to edit, "card" to show
    :param title: the dialog title (default: the model class name)
    :param submit_label: the text of the Submit button (form mode)
    """

    def __init__(
        self,
        model: type[M] | M,
        *,
        factory: FieldFactory | None = None,
        mode: Literal["form", "card"] = "form",
        title: str | None = None,
        submit_label: str = "Save",
        depth: int = 0,
    ) -> None:
        super().__init__()
        self.factory = factory or FieldFactory.default()
        self.form: PydanticForm[M] | None = None
        cls = _model_class(model)
        with self, ui.card().classes("w-[40rem] max-w-full"):
            ui.label(title or cls.__name__).classes("text-h6")
            if mode == "form":
                self.form = PydanticForm(model, factory=self.factory, show_submit=False, depth=depth)
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: self.submit(None)).props("flat")
                    ui.button(submit_label, icon="check", on_click=self._save)
            else:
                if isinstance(model, type):
                    raise TypeError("PydanticDialog(mode='card') needs a model instance")
                PydanticCard(model, factory=self.factory, depth=depth).props("flat").classes("w-full")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Close", on_click=lambda: self.submit(None)).props("flat")

    def _save(self) -> None:
        assert self.form is not None
        model = self.form.validate()
        if model is not None:
            self.submit(model)
