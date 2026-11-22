"""``pyproject.toml`` as a pydantic model, for the keys a uv project is driven by.

Only the managed subset is typed (``[project]``, ``[dependency-groups]``,
``[tool.uv]``). Every table allows extra keys, so anything else in the file
(other tools, keys uv adds later) is kept on the model and written back.

:func:`dump` merges a model into the file's existing text with ``tomlkit``:
values that did not change keep their formatting and comments, so the file
stays good to edit by hand.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tomlkit
from pydantic import BaseModel, ConfigDict, Field
from tomlkit.items import Array, Table


class _Table(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True, validate_assignment=True)


class Index(_Table):
    """One ``[[tool.uv.index]]``. Indexes are tried in the order listed;
    ``default`` replaces PyPI (uv's default index); ``explicit`` means only
    packages pinned to it in ``[tool.uv.sources]`` come from it."""

    url: str
    name: str | None = None
    default: bool | None = None
    explicit: bool | None = None


class Source(_Table):
    """One entry of ``[tool.uv.sources]``: a path (``editable`` for a local
    checkout), an index by name, a git repository or a URL."""

    path: str | None = None
    editable: bool | None = None
    index: str | None = None
    git: str | None = None
    url: str | None = None
    marker: str | None = None


class UvSettings(_Table):
    """``[tool.uv]``."""

    package: bool | None = None  # False: a virtual project (only its dependencies are installed)
    index: list[Index] = Field(default_factory=list)
    sources: dict[str, Source | list[Source]] = Field(default_factory=dict)
    find_links: list[str] = Field(default_factory=list, alias="find-links")
    no_index: bool | None = Field(default=None, alias="no-index")
    environments: list[str] = Field(default_factory=list)  # markers the lock is resolved for


class Tool(_Table):
    uv: UvSettings | None = None


class Project(_Table):
    """``[project]``."""

    name: str
    version: str | None = None
    description: str | None = None
    requires_python: str | None = Field(default=None, alias="requires-python")
    dependencies: list[str] = Field(default_factory=list)
    optional_dependencies: dict[str, list[str]] = Field(default_factory=dict, alias="optional-dependencies")


class PyProject(_Table):
    """A whole ``pyproject.toml``."""

    project: Project
    dependency_groups: dict[str, list[Any]] = Field(default_factory=dict, alias="dependency-groups")
    tool: Tool = Field(default_factory=Tool)

    @property
    def uv(self) -> UvSettings:
        """``[tool.uv]``, created when missing."""
        if self.tool.uv is None:
            self.tool.uv = UvSettings()
        return self.tool.uv

    @classmethod
    def parse(cls, text: str) -> PyProject:
        return cls.model_validate(tomlkit.parse(text).unwrap())

    @classmethod
    def read(cls, path: Path) -> PyProject:
        return cls.parse(Path(path).read_text(encoding="utf-8"))

    def data(self) -> dict[str, Any]:
        """The file's content as plain values (TOML key names, no ``None``)."""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


# -- writing --------------------------------------------------------------------------

_INLINE_UNDER = {"sources"}  # [tool.uv.sources] entries are written as inline tables
# Requirement lists are written one item per line, even a single one, to edit by hand.
_REQUIREMENT_LISTS = {"dependencies"}
_REQUIREMENT_TABLES = {"optional-dependencies", "dependency-groups"}


def dump(model: PyProject, existing: str | None = None) -> str:
    """The text of ``model``, merged into ``existing`` (the current file) when
    given. A key that is no longer on the model is removed. An empty list or
    table is only written when the file already has that key."""
    doc = tomlkit.parse(existing) if existing else tomlkit.document()
    _merge(doc, model.data(), path=())
    return tomlkit.dumps(doc)


def _merge(table: Any, data: dict[str, Any], path: tuple[str, ...]) -> None:
    for key in [k for k in table if k not in data]:
        del table[key]
    for key, value in data.items():
        present = key in table
        if not present and value in ([], {}):
            continue
        if present and isinstance(value, dict) and isinstance(table[key], (Table, dict)) and key not in _INLINE_UNDER:
            _merge(table[key], value, (*path, key))
            continue
        if present and _plain(table[key]) == value:
            continue  # unchanged: keep its formatting and comments
        if present and isinstance(value, list) and _edit_array(table[key], value):
            continue
        table[key] = _item(value, (*path, key))


def _edit_array(arr: Any, value: list[Any]) -> bool:
    """Turn the array ``arr`` into ``value`` by deleting and inserting
    items, so the items kept keep their comments. Only for arrays of
    scalars whose kept items stay in the same order; returns False when
    the array must be replaced instead."""
    if not isinstance(arr, Array):
        return False
    old = arr.unwrap()
    scalar = (str, int, float, bool)
    if not all(isinstance(v, scalar) for v in [*old, *value]):
        return False
    if [v for v in old if v in value] != [v for v in value if v in old] or len(set(value)) != len(value):
        return False
    for i in reversed(range(len(old))):
        if old[i] not in value:
            del arr[i]
    for i, v in enumerate(value):
        if v not in old:
            arr.insert(i, v)
    return True


def _plain(item: Any) -> Any:
    return item.unwrap() if hasattr(item, "unwrap") else item


def _item(value: Any, path: tuple[str, ...], *, inline: bool = False) -> Any:
    """A tomlkit item for a new value. ``inline``: inside an array or an
    inline table, where only inline tables are allowed."""
    inline = inline or (len(path) >= 2 and path[-2] in _INLINE_UNDER)
    if isinstance(value, dict):
        if inline:
            t = tomlkit.inline_table()
            t.update({k: _item(v, (*path, k), inline=True) for k, v in value.items()})
            return t
        is_super = (
            bool(value)
            and all(isinstance(v, dict) for v in value.values())
            and (path[-1] if path else None) not in _INLINE_UNDER
        )
        t = tomlkit.table(is_super_table=is_super)
        for k, v in value.items():
            if v in ([], {}):
                continue
            t[k] = _item(v, (*path, k))
        return t
    if isinstance(value, list):
        if value and all(isinstance(v, dict) for v in value) and not inline:
            return tomlkit.item(value)  # an array of tables, e.g. [[tool.uv.index]]
        arr = tomlkit.array()
        arr.extend(_item(v, path, inline=True) for v in value)
        requirements = (path[-1] if path else None) in _REQUIREMENT_LISTS or (
            len(path) >= 2 and path[-2] in _REQUIREMENT_TABLES
        )
        if not inline and (len(value) > 1 or (value and requirements)):
            arr.multiline(True)
        return arr
    return value
