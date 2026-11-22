"""Discover the elements defined by tgzr.libs.nice, and their demo and help."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from importlib import resources
from types import ModuleType

import tgzr.libs.nice
from nicegui.element import Element

GROUPS = ("controls", "data", "layout", "tools")


@dataclass(frozen=True)
class Entry:
    """One element of the package."""

    module_path: str  # public import path relative to tgzr.libs.nice, e.g. "data.sortable"
    name: str  # class name, e.g. "Sortable", or for a tool the module name, e.g. "remote_ui"
    cls: type[Element] | None  # None for a tool (a module with a demo but no element)
    demo: Callable[[], None | Awaitable[None]] | None  # a demo() function, sync or async
    help: str | None  # Markdown
    doc: str = ""  # docstring of the class, or of the tool module

    @property
    def group(self) -> str:
        return self.module_path.split(".", 1)[0]

    @property
    def import_line(self) -> str:
        if self.cls is None:
            parent, _, name = f"tgzr.libs.nice.{self.module_path}".rpartition(".")
            return f"from {parent} import {name}"
        return f"from tgzr.libs.nice.{self.module_path} import {self.name}"

    @property
    def route(self) -> str:
        return f"/{self.module_path}/{self.name}"

    @property
    def summary(self) -> str:
        return self.doc.split("\n\n", 1)[0].replace("\n", " ")


def _public_path(cls: type, module_name: str) -> str:
    """The shortest package path that exports cls (``data.sortable`` rather than ``data.sortable.sortable``)."""
    parts = module_name.split(".")
    for end in range(2, len(parts) + 1):
        candidate = ".".join(parts[:end])
        if getattr(importlib.import_module(candidate), cls.__name__, None) is cls:
            return candidate
    return module_name


def _demo_module(module_path: str) -> ModuleType | None:
    try:
        return importlib.import_module(f"tgzr.libs.nice.demo.{module_path}")
    except ModuleNotFoundError as e:
        if e.name and f"tgzr.libs.nice.demo.{module_path}".startswith(e.name):
            return None  # no demo yet
        raise


def _help(module_path: str) -> str | None:
    package, _, stem = f"tgzr.libs.nice.demo.{module_path}".rpartition(".")
    try:
        return resources.files(package).joinpath(f"{stem}.md").read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError):
        return None


def discover() -> list[Entry]:
    """Every Element subclass defined in tgzr.libs.nice.{controls,data,layout,tools}, plus tools.

    A tool is a module of the package with a demo module but no element (e.g. ``tools.remote_ui``).
    The result is sorted by module path and name.
    """
    found: dict[type, str] = {}
    for group in GROUPS:
        package = importlib.import_module(f"tgzr.libs.nice.{group}")
        modules = [package] + [
            importlib.import_module(info.name)
            for info in pkgutil.walk_packages(package.__path__, prefix=f"{package.__name__}.")
        ]
        for module in modules:
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if issubclass(obj, Element) and obj.__module__ == module.__name__ and not obj.__name__.startswith("_"):
                    found[obj] = _public_path(obj, module.__name__)
    entries = []
    for cls, module_name in found.items():
        module_path = module_name.removeprefix(f"{tgzr.libs.nice.__name__}.")
        demo_module = _demo_module(module_path)
        demo = None
        if demo_module is not None:  # demo_<ClassName>() first: one demo module can show several elements
            demo = getattr(demo_module, f"demo_{cls.__name__}", None) or getattr(demo_module, "demo", None)
        entries.append(Entry(module_path, cls.__name__, cls, demo, _help(module_path), inspect.getdoc(cls) or ""))
    entries.extend(_tools(covered={e.module_path for e in entries}))
    return sorted(entries, key=lambda e: (e.module_path, e.name))


def _tools(covered: set[str]) -> list[Entry]:
    """Demo modules (``tgzr.libs.nice.demo.<path>``) whose ``tgzr.libs.nice.<path>`` defines no element."""
    tools = []
    for group in GROUPS:
        try:
            demo_package = importlib.import_module(f"tgzr.libs.nice.demo.{group}")
        except ModuleNotFoundError:
            continue
        for info in pkgutil.walk_packages(demo_package.__path__, prefix=f"{demo_package.__name__}."):
            demo_module = importlib.import_module(info.name)
            module_path = info.name.removeprefix("tgzr.libs.nice.demo.")
            if module_path in covered or not callable(getattr(demo_module, "demo", None)):
                continue
            module = importlib.import_module(f"tgzr.libs.nice.{module_path}")
            tools.append(
                Entry(
                    module_path,
                    module_path.rpartition(".")[2],
                    None,
                    demo_module.demo,
                    _help(module_path),
                    inspect.getdoc(module) or "",
                )
            )
    return tools
