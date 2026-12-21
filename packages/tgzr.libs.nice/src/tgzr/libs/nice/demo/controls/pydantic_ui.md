## Concepts

- A **`FieldFactory`** picks a **`FieldUI`** for each field of a model.
- A `FieldUI` knows how to edit a field in a form, show it in a card and lay it out in a table.
- **`PydanticCard`**, **`PydanticForm`**, **`PydanticTable`** and **`PydanticDialog`** build their view with a
  factory (default: `FieldFactory.default()`). Nested models and lists of models are handled for you.

```python
from tgzr.libs.nice.controls.pydantic_ui import PydanticCard, PydanticDialog, PydanticForm, PydanticTable

PydanticCard(shot)  # read-only
PydanticForm(Shot, on_submit=save)  # from the defaults; PydanticForm(shot) edits a copy
PydanticTable(shots, on_row_click=open_shot)  # PydanticTable([], Shot) when empty
dialog = PydanticDialog(shot)
new = await dialog
dialog.delete()  # the model, or None if cancelled
```

## Options

Options are given in `typing.Annotated`. Pydantic's own metadata is used as well.

```python
class Shot(BaseModel):
    code: Annotated[str, UI(label="Shot code", hint="like sq010_sh0010")]
    frames: Annotated[int, SliderField.Options(step=10), Field(ge=1, le=500)] = 100
    notes: Annotated[str, TextField.Options(rows=3), UI(order=10, hidden=("table",))] = ""
```

- **`UI(...)`**, common to all fields:
  - `label` and `hint`;
  - `hidden` (`True`, or views among `"card"`, `"form"`, `"table"`);
  - `readonly` and `order`;
  - `classes`, `props` and `style` for the main element.
  Several `UI(...)` merge.
- **`<FieldUI>.Options(...)`** is typed, so your editor completes it. It **selects** that FieldUI for the field and
  configures it. A field can have only one.
- **Pydantic:**
  - `title` gives the label and `description` the hint;
  - `ge`/`gt`/`le`/`lt` give min/max;
  - `max_length` gives a counter;
  - `examples` give autocomplete.
  `X | None` lets the field be cleared (and gives Create/Remove for a nested model).

## Built-in FieldUIs

| FieldUI | used for | Options |
|---|---|---|
| `StrField` | `str` | `password`, `placeholder`, `choices` (a select of suggestions; other values can be typed) |
| `TextField` | via Options only | `rows`, `placeholder` |
| `NumberField` | `int`, `float` | `step`, `precision`, `format` |
| `SliderField` | via Options only (needs bounds) | `min`, `max`, `step`, `format` |
| `BoolField` | `bool` | `checkbox` |
| `ColorField` | `str` with `"format": "color"` in its JSON Schema (`Field(json_schema_extra={"format": "color"})`), or via Options (a CSS color `str`) | `swatch_size` |
| `ChoiceField` | `Enum`, `Literal` | `style`: select, toggle, radio |
| `DateField` | `date`, `datetime` | `format` (cards, tables) |
| `ListField` | lists of str, numbers, Enum, Literal | |
| `ModelField` | a nested model | `collapsed`, `summary` (field name or `"{name} ({kind.value})"`) |
| `ModelListField` | `list[Model]` | `columns` |
| `JsonField` | anything else (fallback) | `rows` |

## Your own FieldUI

```python
class ColorField(FieldUI):
    @dataclass(frozen=True)
    class Options(FieldOptions):
        swatch_size: str = "1rem"

    @classmethod
    def matches(cls, spec: FieldSpec) -> bool:  # for automatic use, once registered
        return spec.annotation is str and spec.name.endswith("color")

    def build_input(self, value):  # form: create the input, give it to apply_ui()
        self.apply_ui(ui.color_input(self.spec.label, value=value, on_change=self.changed))

    def build_display(self, value):  # card (or just override format())
        ...


factory = FieldFactory.default().copy()
factory.register(ColorField)  # or @factory.register; the last registered is tried first
PydanticForm(Asset, factory=factory)
```

- `Annotated[str, ColorField.Options()]` selects it even without registering.
- `get_value`, `set_value` and `set_errors` work on `self.element` by default; override them for composite inputs.
- `column()` and `cell()` shape the table.
- `self.factory` is there to build nested views.

## Validation

- `form.validate()` returns a **new** model or `None`. The given instance is never changed.
- Each pydantic error goes to its field, nested fields included. Errors on list items show under the table.
  Model-level errors show under the form.
- An empty required field is left out, so you get "Field required" rather than an empty string.
- `form.data` gives the raw values, and `form.reset()` puts back the initial ones.

## Nesting

- In forms, a nested model is a bordered sub-form (`ModelField.Options(collapsed=True)` puts it in an expansion).
- A `list[Model]` is a table with Add / Edit / Delete through a dialog form. A row click edits.
- In cards, a nested model is a nested card and a list is a table. In tables, a nested model is its summary and
  a list is its item count.
- Past 5 levels, nested models open in a dialog instead of inline, so self-referencing models stay bounded.
