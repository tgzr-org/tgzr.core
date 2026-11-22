"""FieldFactory: picks the FieldUI of each model field, and builds the views with it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

from .field import FieldSpec, FieldUI
from .options import View

if TYPE_CHECKING:
    from .views import PydanticCard, PydanticDialog, PydanticForm, PydanticTable

F = TypeVar("F", bound=type[FieldUI])
M = TypeVar("M", bound=BaseModel)


class FieldFactory:
    """Maps model fields to FieldUIs.

    A field whose ``Annotated`` metadata holds a FieldUI's ``Options(...)`` uses that FieldUI.
    Otherwise the registered FieldUIs are tried, **last registered first**, and the first whose
    ``matches(spec)`` is true is used.

    ``FieldFactory.default()`` gives a new factory with the built-in FieldUIs. To add your own,
    copy it and register them: nothing global changes.
    """

    def __init__(self, field_uis: Iterable[type[FieldUI]] = ()) -> None:
        self._field_uis: list[type[FieldUI]] = []
        for field_ui in field_uis:
            self.register(field_ui)

    @classmethod
    def default(cls) -> FieldFactory:
        """A new factory with the built-in FieldUIs."""
        from .fields import BUILTIN_FIELD_UIS

        return cls(BUILTIN_FIELD_UIS)

    def copy(self) -> FieldFactory:
        return type(self)(self._field_uis)

    @property
    def field_uis(self) -> tuple[type[FieldUI], ...]:
        """The registered FieldUIs, in registration order."""
        return tuple(self._field_uis)

    def register(self, field_ui: F) -> F:
        """Register a FieldUI; it is tried before the ones registered earlier. Usable as a decorator."""
        if not (isinstance(field_ui, type) and issubclass(field_ui, FieldUI)):
            raise TypeError(f"{field_ui!r} is not a FieldUI subclass")
        if field_ui in self._field_uis:
            self._field_uis.remove(field_ui)
        self._field_uis.append(field_ui)
        return field_ui

    # -- fields ------------------------------------------------------------------------------

    def specs(
        self,
        model: type[BaseModel],
        view: View | None = None,
        *,
        fields: Iterable[str] | None = None,
        exclude: Iterable[str] = (),
    ) -> list[FieldSpec]:
        """The specs of the model's fields shown in ``view``, sorted by ``UI.order`` then declaration."""
        names = list(fields) if fields is not None else list(model.model_fields)
        unknown = [n for n in [*names, *exclude] if n not in model.model_fields]
        if unknown:
            raise ValueError(f"{model.__name__} has no field {', '.join(unknown)}")
        excluded = set(exclude)
        specs = [FieldSpec.from_model(model, name) for name in names if name not in excluded]
        if view is not None:
            specs = [s for s in specs if not s.ui.is_hidden(view)]
        return sorted(specs, key=lambda s: s.ui.order or 0)

    def resolve(self, spec: FieldSpec) -> type[FieldUI]:
        """The FieldUI class for ``spec``."""
        if spec.options is not None:
            owner = type(spec.options).__field_ui__
            if owner is None:
                raise TypeError(
                    f"{spec.model.__name__}.{spec.name}: {type(spec.options).__qualname__} belongs to no FieldUI"
                )
            return owner
        for field_ui in reversed(self._field_uis):
            if field_ui.matches(spec):
                return field_ui
        raise TypeError(f"{spec.model.__name__}.{spec.name}: no FieldUI for {spec.annotation!r}")

    def create(
        self, spec: FieldSpec, view: View, on_change: Callable[[], None] | None = None, *, depth: int = 0
    ) -> FieldUI:
        """A FieldUI instance for ``spec`` in ``view``."""
        return self.resolve(spec)(spec, self, view, on_change, depth=depth)

    # -- views -------------------------------------------------------------------------------

    def card(self, value: M, **kwargs: Any) -> PydanticCard[M]:
        from .views import PydanticCard

        return PydanticCard(value, factory=self, **kwargs)

    def form(self, model: type[M] | M, **kwargs: Any) -> PydanticForm[M]:
        from .views import PydanticForm

        return PydanticForm(model, factory=self, **kwargs)

    def table(self, rows: list[M], model: type[M] | None = None, **kwargs: Any) -> PydanticTable[M]:
        from .views import PydanticTable

        return PydanticTable(rows, model, factory=self, **kwargs)

    def dialog(self, model: type[M] | M, **kwargs: Any) -> PydanticDialog[M]:
        from .views import PydanticDialog

        return PydanticDialog(model, factory=self, **kwargs)
