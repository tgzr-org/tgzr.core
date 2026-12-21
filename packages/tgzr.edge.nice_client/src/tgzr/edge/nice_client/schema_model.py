"""A pydantic model from a module's JSON schema, for ``pydantic_ui`` forms.

The org publishes each command's payload schema and each query's params
schema (``GET /modules/{ns}``). Manage's Module pages edit them with
``tgzr.libs.nice``'s :class:`PydanticForm` instead of V2's hand-written JSON
Schema forms: :func:`model_from_schema` builds a model whose fields have the
schema's types, defaults, titles and descriptions, and keeps a field's
``format`` (``"color"``: a color picker). What it cannot type (nested
objects, unions) becomes a JSON field.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model

__all__ = ["model_from_schema"]

_SIMPLE: dict[str, Any] = {"string": str, "integer": int, "number": float, "boolean": bool}


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref", "")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        return root.get("$defs", {}).get(ref.removeprefix("#/$defs/"), {})
    return schema


def _annotation(prop: dict[str, Any], root: dict[str, Any]) -> tuple[Any, bool]:
    """(annotation, nullable)."""
    prop = _resolve(prop, root)
    options = prop.get("anyOf") or prop.get("oneOf")
    if options:
        non_null = [_resolve(o, root) for o in options if o.get("type") != "null"]
        nullable = len(non_null) < len(options)
        if len(non_null) == 1:
            ann, _ = _annotation(non_null[0], root)
            return ann, nullable
        return Any, nullable
    if "enum" in prop and all(isinstance(v, str) for v in prop["enum"]) and prop["enum"]:
        return Literal[tuple(prop["enum"])], False  # type: ignore[valid-type]
    kind = prop.get("type")
    if kind in _SIMPLE:
        return _SIMPLE[kind], False
    if kind == "array":
        items = _resolve(prop.get("items") or {}, root)
        inner = _SIMPLE.get(items.get("type", ""))
        return (list[inner] if inner else list[Any]), False  # type: ignore[valid-type]
    if kind == "object":
        return dict[str, Any], False
    return Any, False


def _safe(name: str) -> str:
    out = re.sub(r"\W", "_", name)
    return out if out and not out[0].isdigit() and not out.startswith("_") else f"f_{out}"


def model_from_schema(schema: dict[str, Any], name: str = "Params") -> type[BaseModel]:
    """A model for an object schema. Field names that are not Python
    identifiers get an alias, so ``model_dump(by_alias=True)`` gives the
    org's names back."""
    required = set(schema.get("required", []))
    fields: dict[str, Any] = {}
    for prop_name, raw in (schema.get("properties") or {}).items():
        prop = _resolve(raw, schema)
        ann, nullable = _annotation(raw, schema)
        if nullable:
            ann = ann | None
        has_default = "default" in raw or "default" in prop
        default = raw.get("default", prop.get("default"))
        if prop_name not in required and not has_default:
            ann, default, has_default = ann | None, None, True
        kwargs: dict[str, Any] = {
            "title": prop.get("title") or raw.get("title") or prop_name,
            "description": raw.get("description") or prop.get("description") or None,
        }
        if "format" in raw or "format" in prop:  # e.g. "color": pydantic_ui's ColorField matches it
            kwargs["json_schema_extra"] = {"format": raw.get("format", prop.get("format"))}
        safe = _safe(prop_name)
        if safe != prop_name:
            kwargs["alias"] = prop_name
        fields[safe] = (ann, Field(default, **kwargs) if has_default else Field(..., **kwargs))
    model = create_model(_safe(name), **fields)  # type: ignore[call-overload]
    model.model_config["populate_by_name"] = True
    return model
