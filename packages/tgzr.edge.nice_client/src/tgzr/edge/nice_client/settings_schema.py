"""What a settings key's JSON Schema says about its fields (V3-D74, settings.md): read by the
Settings app and by any app editing a settings field (a view's settings cell).

A key's schema comes from ``settings.keys``; the client has no module model. Each top-level field
gets a :class:`FieldInfo`: its title, its kind and the hint that drives its editor:

- ``requirements``, ``env``: a cascading list of operations (``x-tgzr-cascading``);
- ``map``: a cascading map of entries (``x-tgzr-cascading``); its entry names may be chosen from a
  query's rows (``x-tgzr-key-choices`` on the field), and a plain entry's value too
  (``x-tgzr-choices`` on the entries' schema);
- ``choices``: a select of a query's rows (``x-tgzr-choices``);
- ``schema_from``: an object whose schema is a query row's, chosen by another field
  (``x-tgzr-schema-from``);
- ``simple``: anything else, edited with ``PydanticForm`` (``model_from_schema``).

Nothing here touches the UI or the org: the pages and :mod:`.settings_editors` use it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "CASCADING",
    "CHOICES",
    "KEY_CHOICES",
    "SCHEMA_FROM",
    "FieldInfo",
    "Kind",
    "choices_of",
    "fields_of",
    "format_value",
    "resolve",
    "row_schema",
]

CASCADING = "x-tgzr-cascading"
CHOICES = "x-tgzr-choices"
KEY_CHOICES = "x-tgzr-key-choices"
SCHEMA_FROM = "x-tgzr-schema-from"

Kind = Literal["requirements", "env", "map", "choices", "schema_from", "simple"]
_CASCADING_KINDS = ("requirements", "env", "map")


def resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """``schema`` with a local ``$ref`` (``#/$defs/...``) replaced by its definition; the
    keys written next to the ``$ref`` (description, hints) win."""
    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/$defs/"):
        return schema
    target = dict(root.get("$defs", {}).get(ref.removeprefix("#/$defs/"), {}))
    target.update({k: v for k, v in schema.items() if k != "$ref"})
    return target


def _humanize(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


@dataclass(frozen=True)
class FieldInfo:
    """One top-level field of a key."""

    name: str
    title: str
    description: str
    kind: Kind
    schema: dict[str, Any]  # the field's own schema, resolved
    root: dict[str, Any]  # the key's whole schema (for the $defs)
    default: Any = None
    hint: dict[str, Any] = field(default_factory=dict[str, Any])
    key_hint: dict[str, Any] = field(default_factory=dict[str, Any])  # a map's entry names

    @property
    def cascading(self) -> bool:
        return self.kind in _CASCADING_KINDS

    def item_schema(self) -> dict[str, Any]:
        """An operations list's item, or a map's entry, resolved (empty: none)."""
        if self.kind in ("requirements", "env"):
            return resolve(self.schema.get("items") or {}, self.root)
        if self.kind == "map":
            extra = self.schema.get("additionalProperties")
            return resolve(extra, self.root) if isinstance(extra, dict) else {}
        return {}

    @property
    def entry_hint(self) -> dict[str, Any]:
        """A map's plain entries' ``x-tgzr-choices`` (empty: none)."""
        found = self.item_schema().get(CHOICES) if self.kind == "map" else None
        return dict(found) if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownArgumentType]

    def queries(self) -> list[str]:
        """The queries whose rows its hints need."""
        hints = (self.hint, self.key_hint, self.entry_hint)
        return [str(h["query"]) for h in hints if h.get("query")]


def _kind(prop: dict[str, Any], resolved: dict[str, Any]) -> tuple[Kind, dict[str, Any]]:
    cascading = resolved.get(CASCADING)
    if cascading in _CASCADING_KINDS:
        return cascading, {}
    for hint, kind in ((CHOICES, "choices"), (SCHEMA_FROM, "schema_from")):
        value = prop.get(hint, resolved.get(hint))
        if isinstance(value, dict):
            return kind, dict(value)  # type: ignore[return-value]
    return "simple", {}


def _default(prop: dict[str, Any], resolved: dict[str, Any], kind: Kind) -> Any:
    if "default" in prop:
        return prop["default"]
    if "default" in resolved:
        return resolved["default"]
    if kind in ("requirements", "env"):
        return []
    if kind in ("map", "schema_from"):
        return {}
    return None


def fields_of(schema: dict[str, Any]) -> list[FieldInfo]:
    """The key's top-level fields, in the model's order."""
    out: list[FieldInfo] = []
    for name, prop in (schema.get("properties") or {}).items():
        resolved = resolve(prop, schema)
        kind, hint = _kind(prop, resolved)
        key_hint = prop.get(KEY_CHOICES, resolved.get(KEY_CHOICES)) if kind == "map" else None
        out.append(
            FieldInfo(
                name=name,
                # a $ref'd type's own title is its class name: the field's name reads better
                title=prop.get("title") or (resolved.get("title") if "$ref" not in prop else None) or _humanize(name),
                description=prop.get("description") or resolved.get("description") or "",
                kind=kind,
                schema=resolved,
                root=schema,
                default=_default(prop, resolved, kind),
                hint=hint,
                key_hint=dict(key_hint) if isinstance(key_hint, dict) else {},  # pyright: ignore[reportUnknownArgumentType]
            )
        )
    return out


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, dict) else getattr(row, name, None)


def choices_of(rows: list[Any], hint: dict[str, Any], current: Any = None) -> dict[Any, str]:
    """``x-tgzr-choices``: {value: label} from a query's rows; a current value no row has stays
    selectable, marked."""
    out: dict[Any, str] = {}
    for row in rows:
        value = _get(row, hint.get("value", "name"))
        if value is not None:
            out[value] = str(_get(row, hint.get("label", "name")) or value)
    if current not in (None, "") and current not in out:
        out[current] = f"{current} (not installed)"
    return out


def row_schema(rows: list[Any], hint: dict[str, Any], chosen: Any) -> dict[str, Any] | None:
    """``x-tgzr-schema-from``: the schema of the row whose ``match`` is ``chosen`` (None: no row)."""
    for row in rows:
        if _get(row, hint.get("match", "name")) == chosen:
            schema = _get(row, hint.get("schema", "schema"))
            return dict(schema) if isinstance(schema, dict) else {}
    return None


def format_value(value: Any, limit: int = 80) -> str:
    """A value in one short line."""
    if value is None or value == [] or value == {}:
        text = "none"
    elif isinstance(value, str):
        text = value or '""'
    elif isinstance(value, bool | int | float):
        text = str(value).lower() if isinstance(value, bool) else str(value)
    elif isinstance(value, list) and value and all(isinstance(v, dict) and "op" in v for v in value):
        text = ", ".join(format_op(v) for v in value)  # pyright: ignore[reportUnknownArgumentType]
    else:
        text = json.dumps(value, separators=(", ", ": "), default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_op(op: dict[str, Any]) -> str:
    """A cascading operation in words: ``add numpy>=1.26``, ``set STUDIO=acme``."""
    kind = op.get("op", "?")
    if "requirement" in op:
        return f"{kind} {op['requirement']}"
    name, value = op.get("name", ""), op.get("value", "")
    if kind == "set":
        return f"set {name}={value}"
    if kind == "delete":
        return f"delete {name}"
    return f"{kind} {name} {value}".strip()
