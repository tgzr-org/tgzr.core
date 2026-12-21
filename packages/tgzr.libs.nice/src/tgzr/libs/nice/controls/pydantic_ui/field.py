"""FieldSpec (what a model field is) and FieldUI (how to show and edit it)."""

from __future__ import annotations

import types
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Union, get_args, get_origin

from nicegui import ui
from nicegui.element import Element
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from .options import UI, FieldOptions, View

if TYPE_CHECKING:
    from .factory import FieldFactory


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()
"""Returned by ``FieldUI.get_value`` for an empty required field: the form leaves it out, so pydantic
reports "Field required" (an empty string would be a valid ``str``)."""

CONSTRAINT_KEYS = ("ge", "gt", "le", "lt", "min_length", "max_length", "multiple_of", "pattern")


def humanize(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def is_model(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseModel)


@dataclass(frozen=True)
class FieldSpec:
    """A model field, resolved for the UI: unwrapped annotation, options, label, constraints."""

    name: str
    model: type[BaseModel]
    info: FieldInfo
    annotation: Any  # without Annotated and without the None of an Optional
    nullable: bool
    required: bool
    default: Any  # the default value (default_factory called), None when required
    label: str
    hint: str | None
    ui: UI
    options: FieldOptions | None
    constraints: dict[str, Any] = field(default_factory=dict)

    @property
    def origin(self) -> Any:
        """``get_origin`` of the annotation (``list`` for ``list[int]``…)."""
        return get_origin(self.annotation)

    @property
    def args(self) -> tuple[Any, ...]:
        return get_args(self.annotation)

    @property
    def schema_extra(self) -> dict[str, Any]:
        """The field's ``json_schema_extra`` (a dict; empty when unset or a callable), e.g.
        ``{"format": "color"}``: what a model built from a JSON Schema still says about it."""
        extra = self.info.json_schema_extra
        return extra if isinstance(extra, dict) else {}

    @classmethod
    def from_model(cls, model: type[BaseModel], name: str) -> FieldSpec:
        info = model.model_fields[name]
        metadata: list[Any] = list(info.metadata)
        annotation, nullable = info.annotation, False
        title, description = info.title, info.description
        while True:  # unwrap Annotated[...] and X | None, collecting the metadata they carry
            origin = get_origin(annotation)
            if origin is Annotated:
                annotation, *extra = get_args(annotation)
                metadata.extend(extra)
            elif origin in (Union, types.UnionType) and type(None) in get_args(annotation):
                nullable = True
                rest = [a for a in get_args(annotation) if a is not type(None)]
                annotation = rest[0] if len(rest) == 1 else Union[tuple(rest)]  # noqa: UP007
                if len(rest) != 1:
                    break
            else:
                break

        ui_options, field_options, constraints = UI(), None, {}
        flat: list[Any] = []
        for item in metadata:
            if isinstance(item, FieldInfo):  # Field(...) nested inside an Optional[Annotated[...]]
                flat.extend(item.metadata)
                title, description = item.title or title, item.description or description
            else:
                flat.append(item)
        for item in flat:
            if isinstance(item, UI):
                ui_options = ui_options.merge(item)
            elif isinstance(item, FieldOptions):
                if field_options is not None:
                    raise TypeError(
                        f"{model.__name__}.{name}: more than one FieldUI Options in Annotated "
                        f"({type(field_options).__qualname__}, {type(item).__qualname__})"
                    )
                field_options = item
            else:
                for key in CONSTRAINT_KEYS:
                    value = getattr(item, key, None)
                    if value is not None:
                        constraints[key] = value

        required = info.is_required()
        default = None if required else info.get_default(call_default_factory=True)
        return cls(
            name=name,
            model=model,
            info=info,
            annotation=annotation,
            nullable=nullable,
            required=required,
            default=default,
            label=ui_options.label or title or humanize(name),
            hint=ui_options.hint or description,
            ui=ui_options,
            options=field_options,
            constraints=constraints,
        )


class FieldUI:
    """Shows one model field in a card, edits it in a form and lays it out in a table.

    Subclass it to support a new kind of field:

    - ``matches(spec)``: whether this FieldUI handles the field (for automatic selection once
      registered in a ``FieldFactory``);
    - ``class Options(FieldOptions)``: typed settings, given as ``Annotated[T, MyField.Options(...)]``,
      which also select this FieldUI;
    - form: ``build_input``, ``get_value``, ``set_value`` (and ``set_errors`` if the input is not
      ``self.element``);
    - card: ``build_display`` or just ``format``;
    - table: ``column`` and ``cell`` (default: ``format``).
    """

    Options: ClassVar[type[FieldOptions]] = FieldOptions

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "Options" in cls.__dict__:
            cls.Options.__field_ui__ = cls

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:
        """Whether this FieldUI handles that field (default: never; select it with its Options)."""
        return False

    def __init__(
        self,
        spec: FieldSpec,
        factory: FieldFactory,
        view: View,
        on_change: Callable[[], None] | None = None,
        *,
        depth: int = 0,
    ) -> None:
        self.spec = spec
        self.factory = factory
        self.view = view
        self.depth = depth
        self.options = spec.options if isinstance(spec.options, self.Options) else self.Options()
        self.element: Element | None = None  # the main element (the input in a form)
        self._on_change = on_change

    # -- form --------------------------------------------------------------------------------

    def build_input(self, value: Any) -> None:
        """Create the input(s) for ``value`` in the current slot, and set ``self.element``."""
        raise NotImplementedError(f"{type(self).__name__} cannot edit {self.spec.name}")

    def get_value(self) -> Any:
        """The raw value to validate (nested models may give a dict), or ``MISSING`` if left empty."""
        assert self.element is not None
        value = self.element.value  # type: ignore[attr-defined]
        if value == "" or value is None:
            if self.spec.required and not self.spec.nullable:
                return MISSING
            if self.spec.nullable:
                return None
        return value

    def set_value(self, value: Any) -> None:
        assert self.element is not None
        self.element.value = value  # type: ignore[attr-defined]

    def set_errors(self, errors: list[tuple[tuple[Any, ...], str]]) -> None:
        """Show validation errors: (the rest of the error location, message). Empty list: clear."""
        if self.element is None:
            return
        message = "; ".join(f"{'.'.join(map(str, loc))}: {msg}" if loc else msg for loc, msg in errors)
        self.element.props["error"] = bool(errors)
        self.element.props["error-message"] = message or None
        self.element.update()

    def changed(self) -> None:
        """Call when the user changed the value."""
        if self._on_change is not None:
            self._on_change()

    def apply_ui(self, element: Element, *, describe: bool = True) -> Element:
        """Apply the common UI options (and the hint) to ``element``, and make it ``self.element``."""
        options = self.spec.ui
        if options.classes:
            element.classes(options.classes)
        if options.style:
            element.style(options.style)
        if options.props:
            element.props(options.props)
        if options.readonly and self.view == "form":
            element.props["readonly"] = True
        if describe and self.spec.hint:
            element.props["hint"] = self.spec.hint
        self.element = element
        return element

    # -- card --------------------------------------------------------------------------------

    def build_display(self, value: Any) -> None:
        """Show ``value`` read-only in the current slot (the card shows the label)."""
        self.apply_ui(ui.label(self.format(value)).classes("break-words"), describe=False)

    def format(self, value: Any) -> str:
        """``value`` as text, for cards and tables."""
        return "" if value is None else str(value)

    # -- table -------------------------------------------------------------------------------

    def column(self) -> dict[str, Any]:
        """The Quasar table column of this field."""
        return {
            "name": self.spec.name,
            "label": self.spec.label,
            "field": self.spec.name,
            "align": "left",
            "sortable": True,
        }

    def cell(self, value: Any) -> Any:
        """The JSON-able table cell for ``value``."""
        return self.format(value)
