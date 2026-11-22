"""pydantic_ui: cards, forms, tables and dialogs generated from pydantic models.

- ``FieldFactory`` picks a ``FieldUI`` for each field of a model;
- ``PydanticCard``, ``PydanticForm``, ``PydanticTable`` and ``PydanticDialog`` build the views with it;
- ``Annotated[T, UI(...)]`` sets options common to all fields, ``Annotated[T, SomeField.Options(...)]``
  selects and configures a FieldUI; pydantic's own ``Field(title, description, ge, le, …)`` is used too.

Needs NiceGUI and pydantic (which NiceGUI brings).
"""

from .factory import FieldFactory
from .field import MISSING, FieldSpec, FieldUI
from .fields import (
    BoolField,
    ChoiceField,
    ColorField,
    DateField,
    JsonField,
    ListField,
    ModelField,
    ModelListField,
    NumberField,
    SliderField,
    StrField,
    TextField,
)
from .options import UI, FieldOptions, View
from .views import PydanticCard, PydanticDialog, PydanticForm, PydanticTable

__all__ = [
    "MISSING",
    "UI",
    "BoolField",
    "ChoiceField",
    "ColorField",
    "DateField",
    "FieldFactory",
    "FieldOptions",
    "FieldSpec",
    "FieldUI",
    "JsonField",
    "ListField",
    "ModelField",
    "ModelListField",
    "NumberField",
    "PydanticCard",
    "PydanticDialog",
    "PydanticForm",
    "PydanticTable",
    "SliderField",
    "StrField",
    "TextField",
    "View",
]
