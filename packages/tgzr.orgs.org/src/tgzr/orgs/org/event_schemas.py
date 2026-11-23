"""Event JSON Schemas of org modules (V3-D8): which classes, and where.

A module's schemas are committed next to its code: for a module whose
aggregates are defined in package ``P``, the files live in
``<P's folder>/schemas/events/<event_type>/v<N>.json``. Builtins follow the
same rule inside ``tgzr.orgs.org``.

``tgzr.orgs.org schemas export|check`` and the ``schemas`` CI job use this.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterable
from importlib.metadata import entry_points
from pathlib import Path

from tgzr.orgs.eventstore import DomainEvent, OrgAggregate
from tgzr.orgs.eventstore.schemas import check_schemas, export_schemas
from tgzr.orgs.org.modules.api import Module
from tgzr.orgs.org.modules.loader import ENTRY_POINT_GROUP

__all__ = ["check_module", "event_classes", "export_module", "find_modules", "package_dir"]


def event_classes(module: Module) -> list[type[DomainEvent]]:
    """Every event class (``TOPIC`` set) of the module's aggregates."""
    found: dict[str, type[DomainEvent]] = {}
    for spec in module.aggregates.values():
        agg: type[OrgAggregate] = spec.cls
        for value in vars(agg).values():
            if isinstance(value, type) and issubclass(value, DomainEvent) and value.TOPIC:
                found[value.TOPIC] = value
    return [found[t] for t in sorted(found)]


def package_dir(module: Module) -> Path:
    """The folder of the Python package defining the module's aggregates."""
    for spec in module.aggregates.values():
        py_module = sys.modules.get(spec.cls.__module__) or importlib.import_module(spec.cls.__module__)
        file = getattr(py_module, "__file__", None)
        if file:
            return Path(file).parent
    raise ValueError(f"module {module.namespace!r} has no aggregates: it has no events")


def find_modules(names: Iterable[str] = ()) -> list[Module]:
    """The builtins and every installed module (entry points), or only ``names``
    (namespaces or import names of packages exposing a ``Module``)."""
    from tgzr.orgs.org.builtin import BUILTIN_MODULES

    modules: dict[str, Module] = {m.namespace: m for m in BUILTIN_MODULES}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        obj = ep.load()
        if isinstance(obj, Module):
            modules[obj.namespace] = obj
    wanted = list(names)
    if not wanted:
        return list(modules.values())
    out: list[Module] = []
    for name in wanted:
        if name in modules:
            out.append(modules[name])
            continue
        try:
            py = importlib.import_module(name)
        except ImportError as exc:
            raise ValueError(f"{name!r} is neither an installed module namespace nor an importable package") from exc
        found = [v for v in vars(py).values() if isinstance(v, Module)]
        if not found:
            raise ValueError(f"package {name!r} defines no tgzr.orgs.org Module")
        out.extend(found)
    return out


def export_module(module: Module) -> list[Path]:
    classes = event_classes(module)
    return export_schemas(classes, package_dir(module)) if classes else []


def check_module(module: Module) -> list[str]:
    classes = event_classes(module)
    if not classes:
        return []
    return [f"{module.namespace}: {p}" for p in check_schemas(classes, package_dir(module))]


def schema_document(org, event_type: str, version: int) -> dict | None:
    """The committed schema of ``event_type`` v``version`` (``GET /schemas``), or
    the generated one for the current version of a loaded class without files."""
    import json

    from tgzr.orgs.eventstore import aggregate_type_of_event, event_class
    from tgzr.orgs.eventstore.schemas import event_schema, schema_path

    agg_type = aggregate_type_of_event(event_type)
    spec = org.registry.aggregates.get(agg_type)
    cls = event_class(event_type)
    if spec is None or cls is None:
        return None
    module = org.registry.modules[spec.module].module
    try:
        path = schema_path(package_dir(module), event_type, version)
    except ValueError:
        path = None
    if path is not None and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if version == cls.class_version:
        return event_schema(cls)
    return None
