"""Cascading settings types (V3-D61): values that add up down the entity tree.

A settings field (V3-D49) set on a shot normally **replaces** the value inherited from its
project. A field whose type is :class:`Cascading` **cascades** instead: each level's value is
combined with the inherited one by the type's own rule.

- :class:`RequirementOps`: operations on Python package requirements (``add``, ``remove``,
  ``version``), applied in order from the org root to the entity;
- :class:`EnvVarOps`: operations on environment variables (``set``, ``delete``,
  ``prepend_path``, ``append_path``, ``ensure_in_path``);
- :class:`CascadingMap`: a mapping whose entries cascade one by one (a model entry cascades
  field by field: its cascading fields add up, the others replace).

:func:`fold_levels` is the fold itself (settings, entity collections: V3-D66): a model's raw
values set at each level, from the most general, give the effective model, the level each
field comes from, and what was skipped.

A level's operations are kept as written; :meth:`RequirementOps.apply` and
:meth:`EnvVarOps.apply` turn the cascaded operations into requirements or variables::

    ops = RequirementOps.cascade(project_ops, shot_ops)
    requirements = ops.apply()  # ["numpy>=1.26", "studio-tools"]

Only pydantic and the standard library are imported (``packaging`` lazily, to check
requirements).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from typing import Any, Generic, Literal, TypeVar, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError, field_validator, model_validator

__all__ = [
    "Cascading",
    "CascadingMap",
    "EnvVarOp",
    "EnvVarOps",
    "RequirementOp",
    "RequirementOps",
    "cascade_field",
    "cascade_values",
    "entry_sources",
    "fold_levels",
    "is_cascading",
]

_NAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


HINT = "x-tgzr-cascading"
"""The JSON Schema key naming a cascading type (``requirements``, ``env``, ``map``): editors
built from a key's schema find these types by it (V3-D74)."""


class Cascading:
    """A settings type that cascades: :meth:`cascade_raw` combines the inherited raw (JSON)
    value with a level's raw value. Subclasses are pydantic models, and say which kind they are
    in their JSON Schema (:data:`HINT`)."""

    @classmethod
    def cascade_raw(cls, inherited: Any, value: Any) -> Any:
        raise NotImplementedError


def is_cascading(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, Cascading)


def cascade_field(annotation: Any, inherited: Any, value: Any) -> Any:
    """A field's raw value at a level: cascaded when its type cascades, else ``value``."""
    if inherited is not None and is_cascading(annotation):
        return annotation.cascade_raw(inherited, value)
    return value


def cascade_values(model: type[BaseModel], inherited: Mapping[str, Any], values: Mapping[str, Any]) -> dict[str, Any]:
    """A model's raw values at a level: each field of ``values`` cascades onto ``inherited``."""
    out = dict(inherited)
    for name, value in values.items():
        info = model.model_fields.get(name)
        out[name] = cascade_field(info.annotation if info else None, inherited.get(name), value)
    return out


M = TypeVar("M", bound=BaseModel)


def fold_levels(
    model: type[M], levels: Sequence[tuple[str, Mapping[str, Any]]]
) -> tuple[M, dict[str, str], list[tuple[str, str, str]]]:
    """``levels``: (level, raw values set there) from the most general. Returns the effective
    model, the level of each field set somewhere (the last one, for a cascading field), and
    the (level, field, reason) skipped: a field no longer in the model, or a value that no
    longer validates (the field then keeps what the levels above gave). Per field, the closest
    level wins, except for cascading types, which combine each level's value with the
    inherited one (V3-D61)."""
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    ignored: list[tuple[str, str, str]] = []
    fields = model.model_fields
    for level, raw in levels:
        for name, value in raw.items():
            if name not in fields:
                ignored.append((level, name, "not in the model any more"))
                continue
            value = cascade_field(fields[name].annotation, values.get(name), value)
            try:
                model.model_validate({**values, name: value})
            except ValidationError as e:
                if any(err["loc"] and err["loc"][0] == name for err in e.errors()):
                    ignored.append((level, name, "no longer a valid value"))
                    continue
            values[name] = value
            sources[name] = level
    return model.model_validate(values), sources, ignored


def entry_sources(model: type[BaseModel], levels: Sequence[tuple[str, Mapping[str, Any]]]) -> dict[str, dict[str, str]]:
    """Per :class:`CascadingMap` field of ``model``, per entry, the last level that set it
    (``levels`` as for :func:`fold_levels`). Fields no level sets are left out."""
    out: dict[str, dict[str, str]] = {}
    fields = model.model_fields
    for level, raw in levels:
        for name, value in raw.items():
            info = fields.get(name)
            if info is None or not _is_map(info.annotation) or not isinstance(value, Mapping):
                continue
            entries = cast(Mapping[Any, Any], value)
            for entry in entries:
                out.setdefault(name, {})[str(entry)] = level
    return out


def _is_map(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, CascadingMap)


# -- requirements --------------------------------------------------------------------------------


class RequirementOp(BaseModel):
    """One operation on the inherited requirements.

    - ``add``: a PEP 508 requirement (``numpy>=1.26``); it replaces an inherited one of the
      same package;
    - ``remove``: a package name (``numpy``);
    - ``version``: a package name and its new version specifier (``numpy>=2``); it changes
      only the specifier of an inherited requirement, and does nothing when the package is
      not required (:meth:`RequirementOps.explain` says so).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["add", "remove", "version"]
    requirement: str = Field(min_length=1, max_length=500, description="PEP 508; for 'remove', a bare name")

    @field_validator("requirement")
    @classmethod
    def _requirement(cls, v: str, info: Any) -> str:
        v = v.strip()
        if info.data.get("op") == "remove":
            if not _NAME.match(v):
                raise ValueError(f"'remove' takes a bare package name, got {v!r}")
            return v
        try:
            from packaging.requirements import InvalidRequirement, Requirement
        except ImportError:  # pragma: no cover - checked where packaging is installed
            return v
        try:
            req = Requirement(v)
        except InvalidRequirement as e:
            raise ValueError(f"invalid requirement {v!r}: {e}") from None
        if req.url:
            raise ValueError(f"{v!r} is a URL requirement; packages come from the org's trusted indexes")
        return v

    @property
    def name(self) -> str:
        if self.op == "remove":
            return _canonical(self.requirement)
        m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", self.requirement)
        return _canonical(m.group(1) if m else self.requirement)


class RequirementOps(RootModel[list[RequirementOp]], Cascading):
    """Requirement operations, applied in order; they cascade by concatenation."""

    model_config = ConfigDict(json_schema_extra={HINT: "requirements"})

    root: list[RequirementOp] = Field(default_factory=list[RequirementOp])

    @classmethod
    def of(cls, *ops: tuple[str, str]) -> RequirementOps:
        return cls([RequirementOp(op=op, requirement=r) for op, r in ops])  # type: ignore[arg-type]

    @classmethod
    def cascade_raw(cls, inherited: Any, value: Any) -> Any:
        return [*(inherited or []), *(value or [])]

    @classmethod
    def cascade(cls, *levels: RequirementOps) -> RequirementOps:
        return cls([op for level in levels for op in level.root])

    def apply(self, inherited: Sequence[str] = ()) -> list[str]:
        """The requirements after the operations, sorted by package name."""
        return [r for _name, r in sorted(self._fold(inherited)[0].items())]

    def explain(self, inherited: Sequence[str] = ()) -> list[str]:
        """One sentence per operation that had no effect."""
        return self._fold(inherited)[1]

    def _fold(self, inherited: Sequence[str]) -> tuple[dict[str, str], list[str]]:
        reqs: dict[str, str] = {}
        for r in inherited:
            op = RequirementOp(op="add", requirement=r)
            reqs[op.name] = op.requirement
        notes: list[str] = []
        for op in self.root:
            if op.op == "add":
                reqs[op.name] = op.requirement
            elif op.op == "remove":
                if reqs.pop(op.name, None) is None:
                    notes.append(f"remove {op.requirement}: not required")
            elif op.name in reqs:
                reqs[op.name] = _with_specifier(reqs[op.name], op.requirement)
            else:
                notes.append(f"version {op.requirement}: {op.name} is not required")
        return reqs, notes


def _with_specifier(current: str, new: str) -> str:
    """``current`` (extras and markers kept) with ``new``'s version specifier."""
    from packaging.requirements import Requirement

    cur, upd = Requirement(current), Requirement(new)
    extras = f"[{','.join(sorted(cur.extras))}]" if cur.extras else ""
    marker = f"; {cur.marker}" if cur.marker else ""
    return f"{cur.name}{extras}{upd.specifier}{marker}"


# -- environment variables ---------------------------------------------------------------------------


class EnvVarOp(BaseModel):
    """One operation on the environment variables.

    - ``set``: the variable's value;
    - ``delete``: the variable is removed (``value`` unused);
    - ``prepend_path`` / ``append_path``: ``value`` is put first / last in the variable, a list
      of paths separated by the computer's separator (``;`` on Windows, ``:`` elsewhere);
    - ``ensure_in_path``: ``value`` is appended unless the variable already lists it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: Literal["set", "delete", "prepend_path", "append_path", "ensure_in_path"]
    name: str = Field(min_length=1, max_length=200)
    value: str = Field(default="", max_length=4000)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not _ENV_NAME.match(v):
            raise ValueError(f"invalid environment variable name {v!r}")
        return v

    @model_validator(mode="after")
    def _value(self) -> EnvVarOp:
        if self.op != "delete" and self.op != "set" and not self.value:
            raise ValueError(f"'{self.op}' needs a value")
        return self


class EnvVarOps(RootModel[list[EnvVarOp]], Cascading):
    """Environment variable operations, applied in order; they cascade by concatenation."""

    model_config = ConfigDict(json_schema_extra={HINT: "env"})

    root: list[EnvVarOp] = Field(default_factory=list[EnvVarOp])

    @classmethod
    def of(cls, *ops: tuple[str, str, str] | tuple[str, str]) -> EnvVarOps:
        out: list[EnvVarOp] = []
        for o in ops:
            out.append(EnvVarOp(op=o[0], name=o[1], value=o[2] if len(o) > 2 else ""))  # type: ignore[arg-type,misc]
        return cls(out)

    @classmethod
    def cascade_raw(cls, inherited: Any, value: Any) -> Any:
        return [*(inherited or []), *(value or [])]

    @classmethod
    def cascade(cls, *levels: EnvVarOps) -> EnvVarOps:
        return cls([op for level in levels for op in level.root])

    def apply(self, base: Mapping[str, str] | None = None, *, pathsep: str = os.pathsep) -> dict[str, str]:
        """``base`` (default: empty) after the operations."""
        env = dict(base or {})
        for op in self.root:
            if op.op == "set":
                env[op.name] = op.value
            elif op.op == "delete":
                env.pop(op.name, None)
            else:
                parts = [p for p in env.get(op.name, "").split(pathsep) if p]
                if op.op == "prepend_path":
                    parts = [op.value, *parts]
                elif op.op == "append_path":
                    parts = [*parts, op.value]
                elif op.value not in parts:
                    parts.append(op.value)
                env[op.name] = pathsep.join(parts)
        return env


# -- maps ------------------------------------------------------------------------------------------

V = TypeVar("V")


class CascadingMap(RootModel[dict[str, V]], Cascading, Generic[V]):
    """A mapping whose entries cascade one by one: a level's entry is added, or combined
    with the inherited entry of the same key (a model entry field by field: its cascading
    fields add up, its other fields replace; any other entry replaces)."""

    model_config = ConfigDict(json_schema_extra={HINT: "map"})

    root: dict[str, V] = Field(default_factory=dict)

    @classmethod
    def _entry_type(cls) -> Any:
        args = get_args(cls.model_fields["root"].annotation)
        return args[1] if len(args) == 2 else None

    @classmethod
    def cascade_raw(cls, inherited: Any, value: Any) -> Any:
        out = dict(inherited or {})
        entry = cls._entry_type()
        items: dict[str, Any] = dict(value or {})
        for key, v in items.items():
            if key in out and isinstance(entry, type) and issubclass(entry, BaseModel) and isinstance(v, Mapping):
                out[key] = cascade_values(entry, out[key] or {}, v)  # pyright: ignore[reportUnknownArgumentType]
            else:
                out[key] = cascade_field(entry, out.get(key), v)
        return out
