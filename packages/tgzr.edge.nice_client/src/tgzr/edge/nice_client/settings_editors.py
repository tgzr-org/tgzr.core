"""Settings field editors: one per field kind (:mod:`.settings_schema`), each giving the raw JSON
value the level sets (V3-D74).

- a simple field: a one-field ``PydanticForm`` (``model_from_schema``);
- ``choices``: a select of the hint's query rows;
- ``schema_from``: a form of the schema the other field chose;
- ``requirements``, ``env``: a list of operations, each a row of inputs;
- ``map``: this level's entries; a model entry's fields each "set here" or left inherited. The
  new entry's name is a select with ``x-tgzr-key-choices``, a plain entry's value with
  ``x-tgzr-choices`` on the entries' schema.

:func:`make_editor` picks the editor; ``value()`` validates and raises :class:`EditorInvalid`
with what to fix. Hint rows (``Hints``) are read by the page before the editors are built
(each ``FieldInfo.queries()`` names them). Used by the Settings app and by views' settings cells.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from nicegui import ui
from pydantic import BaseModel, ValidationError
from tgzr.edge.nice_client.schema_model import model_from_schema
from tgzr.libs.nice.controls.pydantic_ui import PydanticForm

from .settings_schema import FieldInfo, choices_of, fields_of, format_value, row_schema

__all__ = ["Editor", "EditorInvalid", "Hints", "make_editor"]


class EditorInvalid(ValueError):
    """A value the user typed does not validate; the message names the field."""


@dataclass
class Hints:
    """The rows of the hints' queries (query name -> rows), and how to read another field's
    current value (``schema_from``)."""

    rows: dict[str, list[Any]] = field(default_factory=dict[str, list[Any]])
    value_of: Callable[[str], Any] = lambda _name: None


class Editor:
    """Edits one field's value at a level."""

    def __init__(self, info: FieldInfo, marker: str) -> None:
        self.info = info
        self.marker = marker

    def value(self) -> Any:
        raise NotImplementedError


def _single_model(info: FieldInfo) -> type[BaseModel]:
    schema = {
        "type": "object",
        "properties": {info.name: {**info.schema, "title": info.title}},
        "$defs": info.root.get("$defs", {}),
    }
    if info.default is not None or "default" in info.schema:
        schema["properties"][info.name]["default"] = info.default
    return model_from_schema(schema, f"Field_{info.name}")


def _instance(model: type[BaseModel], values: Mapping[str, Any]) -> BaseModel:
    try:
        return model.model_validate(dict(values))
    except ValidationError:
        return model.model_construct(**dict(values))


def _errors(prefix: str, e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"])
        parts.append(f"{prefix}{'.' + loc if loc else ''}: {err['msg']}")
    return "; ".join(parts)


class SimpleEditor(Editor):
    """A one-field ``PydanticForm`` built from the field's schema."""

    def __init__(self, info: FieldInfo, value: Any, marker: str) -> None:
        super().__init__(info, marker)
        self._model = _single_model(info)
        self._form = PydanticForm(_instance(self._model, {info.name: value}), show_submit=False).mark(marker)

    def value(self) -> Any:
        model = self._form.validate()
        if model is None:
            raise EditorInvalid(f"{self.info.title}: check the value")
        return model.model_dump(mode="json", by_alias=True)[self.info.name]


class ChoicesEditor(Editor):
    """``x-tgzr-choices``: a select of the query's rows."""

    def __init__(self, info: FieldInfo, value: Any, rows: list[Any], marker: str, on_change: Callable[[], Any]) -> None:
        super().__init__(info, marker)
        options = choices_of(rows, info.hint, value)
        self._select = (
            ui.select(options, value=value if value in options else None, label=info.title, on_change=on_change)
            .classes("min-w-64")
            .mark(marker)
        )

    def value(self) -> Any:
        if self._select.value is None:
            raise EditorInvalid(f"{self.info.title}: choose one")
        return self._select.value


class SchemaFromEditor(Editor):
    """``x-tgzr-schema-from``: a form of the schema chosen by another field."""

    def __init__(self, info: FieldInfo, value: Any, rows: list[Any], chosen: Any, marker: str) -> None:
        super().__init__(info, marker)
        schema = row_schema(rows, info.hint, chosen)
        self._form: PydanticForm[Any] | None = None
        self._raw: Any = value
        if schema is None:
            ui.label(
                f"Unknown {info.hint.get('field', 'choice')} {chosen!r}: its {info.title.lower()} cannot be edited"
            ).classes("text-warning").mark(marker)
        elif not schema.get("properties"):
            self._raw = {}
            ui.label(f"No {info.title.lower()} for {chosen}").classes("opacity-70").mark(marker)
        else:
            model = model_from_schema(schema, f"Options_{info.name}")
            self._form = PydanticForm(_instance(model, value or {}), show_submit=False).mark(marker)

    def value(self) -> Any:
        if self._form is None:
            return self._raw
        model = self._form.validate()
        if model is None:
            raise EditorInvalid(f"{self.info.title}: check the values")
        return model.model_dump(mode="json", by_alias=True)


def _sub_fields(info: FieldInfo, schema: dict[str, Any]) -> list[FieldInfo]:
    return fields_of({**schema, "$defs": info.root.get("$defs", {})})


class OpsEditor(Editor):
    """A cascading list of operations: one row of inputs per operation, in order."""

    def __init__(self, info: FieldInfo, value: Any, marker: str) -> None:
        super().__init__(info, marker)
        self._item = info.item_schema()
        self._fields = _sub_fields(info, self._item)
        self._rows: list[list[SimpleEditor]] = []
        self._values: list[dict[str, Any]] = [dict(v) for v in (value or []) if isinstance(v, Mapping)]
        with ui.column().classes("w-full gap-1").mark(marker) as self._box:
            self._list = ui.column().classes("w-full gap-1")
            ui.button("Add operation", icon="add", on_click=self._add).props("flat dense").mark(f"{marker}-add")
        self._draw()

    def _capture(self) -> None:
        """Keep what was typed before the rows are drawn again (invalid rows as they are)."""
        out = []
        for row in self._rows:
            values: dict[str, Any] = {}
            for editor in row:
                try:
                    values[editor.info.name] = editor.value()
                except EditorInvalid:
                    values[editor.info.name] = editor._form.data.get(editor.info.name)  # noqa: SLF001
            out.append(values)
        self._values = out

    def _draw(self) -> None:
        self._list.clear()
        self._rows = []
        with self._list:
            if not self._values:
                ui.label("No operation at this level").classes("text-xs opacity-60")
            for i, op in enumerate(self._values):
                with ui.row().classes("w-full items-start gap-2 no-wrap").mark(f"{self.marker}-{i}"):
                    row = []
                    for sub in self._fields:
                        with ui.element("div").classes("grow" if sub.name != "op" else "w-40"):
                            row.append(
                                SimpleEditor(sub, op.get(sub.name, sub.default), f"{self.marker}-{i}-{sub.name}")
                            )
                    self._rows.append(row)
                    ui.button(icon="arrow_upward", on_click=partial(self._move, i)).props("flat dense round").tooltip(
                        "Move up"
                    ).set_enabled(i > 0)
                    ui.button(icon="delete", on_click=partial(self._remove, i)).props("flat dense round").tooltip(
                        "Remove"
                    ).mark(f"{self.marker}-{i}-remove")

    def _add(self) -> None:
        self._capture()
        first = self._fields[0] if self._fields else None
        choices = (first.schema.get("enum") or [None]) if first is not None else [None]
        self._values.append({first.name: choices[0]} if first is not None else {})
        self._draw()

    def _remove(self, i: int) -> None:
        self._capture()
        del self._values[i]
        self._draw()

    def _move(self, i: int) -> None:
        self._capture()
        self._values[i - 1], self._values[i] = self._values[i], self._values[i - 1]
        self._draw()

    def value(self) -> Any:
        out = []
        for i, row in enumerate(self._rows):
            op = {}
            for editor in row:
                try:
                    op[editor.info.name] = editor.value()
                except EditorInvalid as e:
                    raise EditorInvalid(f"{self.info.title}, operation {i + 1}: {e}") from None
            out.append(op)
        return out


class _EntryEditor:
    """One entry of a map at this level: a model entry's fields each set here or inherited;
    any other entry, one value."""

    def __init__(self, info: FieldInfo, key: str, raw: Any, inherited: Any, marker: str, hints: Hints) -> None:
        self.key = key
        self._info = info
        self._schema = info.item_schema()
        self._fields = _sub_fields(info, self._schema) if self._schema.get("properties") else []
        self._set: dict[str, ui.checkbox] = {}
        self._editors: dict[str, Editor] = {}
        if not self._fields:
            query = str(info.entry_hint.get("query", ""))
            kind = "choices" if query in hints.rows else "simple"
            entry = FieldInfo(
                name="value",
                title=key,
                description="",
                kind=kind,
                schema=self._schema,
                root=info.root,
                hint=info.entry_hint,
            )
            self._single: Editor | None = make_editor(entry, raw, f"{marker}-value", hints)
            return
        self._single = None
        raw = raw if isinstance(raw, Mapping) else {}
        inherited = inherited if isinstance(inherited, Mapping) else {}
        for sub in self._fields:
            with ui.row().classes("w-full items-start gap-2 no-wrap"):
                box = ui.checkbox("", value=sub.name in raw).tooltip("Set here").mark(f"{marker}-{sub.name}-set")
                self._set[sub.name] = box
                holder = ui.column().classes("grow gap-0")
                start = raw.get(sub.name, inherited.get(sub.name, sub.default))
                with holder:
                    if sub.cascading:  # a simple field's form shows its own label
                        ui.label(sub.title).classes("text-xs opacity-70")
                    editor = make_editor(sub, copy.deepcopy(start), f"{marker}-{sub.name}", hints)
                    self._editors[sub.name] = editor
                    ui.label(f"inherited: {format_value(inherited.get(sub.name, sub.default))}").classes(
                        "text-xs opacity-60"
                    )
                holder.bind_visibility_from(box, "value")
                with ui.element("div") as off:
                    ui.label(f"{sub.title}: {format_value(inherited.get(sub.name, sub.default))} (inherited)").classes(
                        "text-sm opacity-60"
                    )
                off.bind_visibility_from(box, "value", backward=lambda v: not v)

    def value(self) -> Any:
        if self._single is not None:
            return self._single.value()
        out = {}
        for name, box in self._set.items():
            if box.value:
                try:
                    out[name] = self._editors[name].value()
                except EditorInvalid as e:
                    raise EditorInvalid(f"{self._info.title} {self.key}: {e}") from None
        return out


class MapEditor(Editor):
    """A cascading map: this level's entries (added, or changing an inherited one), and the
    inherited entries read-only, each with the level it comes from."""

    def __init__(
        self,
        info: FieldInfo,
        value: Any,
        marker: str,
        inherited: Mapping[str, Any] | None = None,
        origins: Mapping[str, str] | None = None,
        hints: Hints | None = None,
    ) -> None:
        super().__init__(info, marker)
        self._hints = hints or Hints()
        query = str(info.key_hint.get("query", ""))
        self._key_rows: list[Any] | None = self._hints.rows.get(query) if query else None
        self._raw: dict[str, Any] = dict(value or {}) if isinstance(value, Mapping) else {}
        self._inherited = dict(inherited or {})
        self._origins = dict(origins or {})
        self._entries: dict[str, _EntryEditor] = {}
        with ui.column().classes("w-full gap-2").mark(marker):
            self._list = ui.column().classes("w-full gap-2")
            with ui.row().classes("items-center gap-2"):
                if self._key_rows is not None:  # x-tgzr-key-choices: the entry names a query's row
                    self._new: Any = ui.select({}, label="New entry").props("dense").classes("min-w-48")
                else:
                    self._new = ui.input("New entry").props("dense")
                self._new.mark(f"{marker}-new")
                ui.button("Add", icon="add", on_click=self._add_new).props("flat dense").mark(f"{marker}-add")
            self._others = ui.column().classes("w-full gap-0")
        self._draw()

    def _capture(self) -> None:
        for key, entry in self._entries.items():
            try:
                self._raw[key] = entry.value()
            except EditorInvalid:
                pass

    def _draw(self) -> None:
        self._list.clear()
        self._others.clear()
        self._entries = {}
        with self._list:
            if not self._raw:
                ui.label("No entry at this level").classes("text-xs opacity-60")
            for key in self._raw:
                with ui.card().classes("w-full p-2").props("flat bordered").mark(f"{self.marker}-entry-{key}"):
                    with ui.row().classes("w-full items-center"):
                        ui.label(key).classes("font-medium")
                        if key in self._origins and key in self._inherited:
                            ui.label(f"changes the entry from {self._origins[key]}").classes("text-xs opacity-60")
                        ui.space()
                        ui.button(icon="delete", on_click=partial(self._remove, key)).props("flat dense round").tooltip(
                            "Remove from this level"
                        ).mark(f"{self.marker}-entry-{key}-remove")
                    self._entries[key] = _EntryEditor(
                        self.info,
                        key,
                        self._raw[key],
                        self._inherited.get(key),
                        f"{self.marker}-entry-{key}",
                        self._hints,
                    )
        with self._others:
            others = [k for k in self._inherited if k not in self._raw]
            if others:
                ui.label("Inherited entries").classes("text-xs opacity-70")
            for key in others:
                with ui.row().classes("items-center gap-2").mark(f"{self.marker}-inherited-{key}"):
                    ui.label(key).classes("font-medium")
                    ui.label(format_value(self._inherited[key])).classes("text-sm opacity-70")
                    ui.label(f"from {self._origins.get(key, 'above')}").classes("text-xs opacity-60")
                    ui.button("Change here", on_click=partial(self._add, key)).props("flat dense").mark(
                        f"{self.marker}-inherited-{key}-change"
                    )
        if self._key_rows is not None:  # the names not set at this level yet
            options = choices_of(self._key_rows, self.info.key_hint)
            self._new.set_options({k: v for k, v in options.items() if k not in self._raw})

    def _add(self, key: str) -> None:
        self._capture()
        schema = self.info.item_schema()
        self._raw[key] = {} if schema.get("properties") else self._inherited.get(key)
        self._draw()

    def _add_new(self) -> None:
        key = (self._new.value or "").strip()
        if not key:
            ui.notify("Name the entry first", type="warning")
            return
        if key in self._raw:
            ui.notify(f"{key} is already set at this level", type="warning")
            return
        self._new.value = None if self._key_rows is not None else ""
        self._add(key)

    def _remove(self, key: str) -> None:
        self._capture()
        self._raw.pop(key, None)
        self._draw()

    def value(self) -> Any:
        return {key: entry.value() for key, entry in self._entries.items()}


def make_editor(
    info: FieldInfo,
    value: Any,
    marker: str,
    hints: Hints,
    *,
    inherited: Any = None,
    origins: Mapping[str, str] | None = None,
    on_change: Callable[[], Any] = lambda: None,
) -> Editor:
    """The editor of ``info`` starting from ``value``, in the current slot. ``inherited`` and
    ``origins``: a map's inherited entries and the level of each."""
    if info.kind in ("requirements", "env"):
        return OpsEditor(info, value, marker)
    if info.kind == "map":
        return MapEditor(info, value, marker, inherited if isinstance(inherited, Mapping) else {}, origins, hints)
    query = str(info.hint.get("query", ""))
    if info.kind == "choices" and query in hints.rows:
        return ChoicesEditor(info, value, hints.rows[query], marker, on_change)
    if info.kind == "schema_from" and query in hints.rows:
        chosen = hints.value_of(str(info.hint.get("field", "")))
        return SchemaFromEditor(info, value, hints.rows[query], chosen, marker)
    return SimpleEditor(info, value, marker)
