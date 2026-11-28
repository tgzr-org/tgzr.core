"""Event JSON Schemas (V3-D8, event-store.md "Event JSON Schemas").

Events are public API. Each event class has one committed JSON Schema per
version, at ``<package dir>/schemas/events/<event_type>/v<N>.json``:

- :func:`event_schema` generates it (``model_json_schema()`` plus the
  ``x-tgzr-*`` keywords);
- :func:`export_schemas` writes the current versions;
- :func:`check_schemas` is what ``tgzr.tools.devops ci schemas`` runs (``tgzr.orgs.org schemas check``):
  1. a file exists for every version from 1 to ``class_version``;
  2. the generated schema of the current version equals the committed file;
  3. a difference is classified: compatible (a new optional property with a
     default, description changes: re-export) or incompatible (bump
     ``class_version`` and add an upcaster);
  4. for each ``N > 1``, the ``examples`` of the older files upcast into
     payloads the current class accepts.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tgzr.orgs.contract import DomainEvent, upcast

__all__ = [
    "SCHEMA_DIR",
    "check_schemas",
    "compatibility_problems",
    "event_schema",
    "export_schemas",
    "schema_path",
]

SCHEMA_DIR = Path("schemas") / "events"
_COSMETIC = {"description", "title", "examples"}
_STREAM_SUBJECT = (None, "originator_id", "stream_id")


def event_schema(cls: type[DomainEvent]) -> dict[str, Any]:
    """The JSON Schema of the current version of ``cls``."""
    schema: dict[str, Any] = cls.model_json_schema()
    schema["x-tgzr-event-type"] = cls.TOPIC
    schema["x-tgzr-schema-version"] = cls.class_version
    props: dict[str, Any] = schema.get("properties", {})
    for name in cls.PERSONAL_FIELDS:
        if name in props:
            props[name]["x-tgzr-personal"] = True
    if cls.DATA_SUBJECT not in _STREAM_SUBJECT:
        schema["x-tgzr-data-subject"] = cls.DATA_SUBJECT
    return schema


def schema_path(package_dir: Path, event_type: str, version: int) -> Path:
    return package_dir / SCHEMA_DIR / event_type / f"v{version}.json"


def _dump(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def export_schemas(classes: Iterable[type[DomainEvent]], package_dir: Path) -> list[Path]:
    """Write the current version's schema of every class; return the files written.

    Older versions' files are never touched: they are history.
    """
    written: list[Path] = []
    for cls in sorted(classes, key=lambda c: c.TOPIC):
        path = schema_path(package_dir, cls.TOPIC, cls.class_version)
        text = _dump(event_schema(cls))
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")  # LF on every OS (committed files)
            written.append(path)
    return written


# Keywords whose keys are names chosen by the module (a field called "title"
# or "description" is a property, not a cosmetic keyword).
_NAME_MAPS = {"properties", "$defs", "patternProperties"}


def _strip(node: Any, names: bool = False) -> Any:
    if isinstance(node, dict):
        items: dict[str, Any] = node  # pyright: ignore[reportUnknownVariableType]
        if names:
            return {k: _strip(v) for k, v in items.items()}
        return {k: _strip(v, k in _NAME_MAPS) for k, v in items.items() if k not in _COSMETIC}
    if isinstance(node, list):
        values: list[Any] = node  # pyright: ignore[reportUnknownVariableType]
        return [_strip(v) for v in values]
    return node


def compatibility_problems(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Why ``new`` cannot replace ``old`` under the same version (empty: compatible).

    Allowed: description/title/examples changes, and new optional properties
    that have a default. Everything else is incompatible.
    """
    problems: list[str] = []
    o, n = _strip(old), _strip(new)
    o_props: dict[str, Any] = o.get("properties", {})
    n_props: dict[str, Any] = n.get("properties", {})
    for name, spec in o_props.items():
        if name not in n_props:
            problems.append(f"property {name!r} was removed")
        elif n_props[name] != spec:
            problems.append(f"property {name!r} changed")
    for name, spec in n_props.items():
        if name not in o_props and "default" not in spec:
            problems.append(f"new property {name!r} has no default")
    added_required = set(n.get("required", [])) - set(o.get("required", []))
    if added_required:
        problems.append(f"properties {sorted(added_required)} became required")
    if o.get("$defs", {}) != n.get("$defs", {}):
        problems.append("nested definitions ($defs) changed")
    for key in sorted(set(o) | set(n)):
        if key in ("properties", "required", "$defs"):
            continue
        if o.get(key) != n.get(key):
            problems.append(f"{key!r} changed")
    return problems


def check_schemas(classes: Iterable[type[DomainEvent]], package_dir: Path) -> list[str]:
    """Problems with the committed schemas of ``classes`` (empty: all good)."""
    problems: list[str] = []
    for cls in sorted(classes, key=lambda c: c.TOPIC):
        topic, current = cls.TOPIC, cls.class_version
        for v in range(1, current + 1):
            if not schema_path(package_dir, topic, v).exists():
                hint = "run `tgzr.orgs.org schemas export`" if v == current else "restore it from git history"
                problems.append(f"{topic}: no schema file for v{v} ({hint})")
        path = schema_path(package_dir, topic, current)
        if not path.exists():
            continue
        committed: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        generated = event_schema(cls)
        if committed != json.loads(_dump(generated)):
            incompatible = compatibility_problems(committed, generated)
            if incompatible:
                problems.append(
                    f"{topic} v{current} changed incompatibly ({'; '.join(incompatible)}): "
                    f"bump class_version to {current + 1} and add upcast_v{current}_v{current + 1}"
                )
            else:
                problems.append(
                    f"{topic} v{current}: the committed schema is stale; run `tgzr.orgs.org schemas export`"
                )
        # Older versions' examples must upcast into valid current payloads.
        for v in range(1, current):
            old_path = schema_path(package_dir, topic, v)
            if not old_path.exists():
                continue
            old: dict[str, Any] = json.loads(old_path.read_text(encoding="utf-8"))
            for i, example in enumerate(old.get("examples", [])):
                try:
                    cls.model_validate(upcast(cls, dict(example), v))
                except Exception as exc:
                    problems.append(f"{topic}: v{v} example {i} does not upcast to a valid v{current}: {exc}")
    return problems
