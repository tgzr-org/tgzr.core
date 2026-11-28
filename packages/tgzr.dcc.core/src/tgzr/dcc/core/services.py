"""The default DCC services, ``WorkFiles`` and ``DccUI`` (V3-D53). No DCC import here.

Each integration implements them at ``DEFAULT`` priority (its module's
``PROVIDES``); a studio replaces one at ``PROD`` with a plugin or a service
package. Plugins declare them in ``requires`` and get them with
``ctx.service(WorkFiles)``.

* :class:`WorkFiles`: the DCC's current file only (current, modified, new,
  open with the one-context-per-process rule, save stamping the context).
  Naming, versions and storage paths stay outside tgzr.core.
* :class:`DccUI`: ``notify``, ``progress`` and ``ask``. ``ask`` takes a
  callback: a Blender dialog cannot block Python code.
* :class:`HeadlessUI`: the background and script implementation: one JSON line
  per notification and progress step, ``ask`` answers at once or raises
  :class:`InputRequired`. It never waits. The ``tgzr.edge.services`` package
  :data:`HEADLESS_UI` gives it to ``tgzr run --with-services`` scripts.
* :func:`form_fields`: the field subset ``ask`` supports, shared by the
  integrations: ``bool``, ``int``, ``float`` (bounds as a range), ``str``,
  ``Literal`` or ``Enum`` (a choice), ``Path``. Labels and hints follow
  ``pydantic_ui``'s conventions (``title``, ``description``).
"""

from __future__ import annotations

import enum
import json
import sys
import types
from abc import abstractmethod
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
from tgzr.libs.services import Provide, Service, ServicePackage, ServicePriority

from .runtime import OpenDecision

__all__ = [
    "HEADLESS_UI",
    "NOTIFY_MARKER",
    "PROGRESS_MARKER",
    "DccUI",
    "FormField",
    "HeadlessUI",
    "InputRequired",
    "Level",
    "Progress",
    "UnsupportedField",
    "WorkFiles",
    "form_fields",
    "form_values",
]

M = TypeVar("M", bound=BaseModel)
Level = Literal["info", "warning", "error"]

NOTIFY_MARKER = "TGZR_NOTIFY:"
PROGRESS_MARKER = "TGZR_PROGRESS:"


class InputRequired(Exception):
    """``ask`` in background mode without complete values: names the missing fields."""

    def __init__(self, title: str, missing: list[str]) -> None:
        super().__init__(f"{title}: input required for {', '.join(missing)} (background mode never prompts)")
        self.title = title
        self.missing = missing


class UnsupportedField(TypeError):
    """A field of an ``ask`` form outside the supported subset."""


# -- the contracts -------------------------------------------------------------------------


class WorkFiles(Service):
    """The DCC's current work file."""

    @abstractmethod
    def current(self) -> Path | None:
        """The open file, or None for an unsaved one."""

    @abstractmethod
    def is_modified(self) -> bool:
        """Unsaved changes in the open file."""

    @abstractmethod
    def new(self) -> None:
        """An empty file (unsaved changes are lost: check :meth:`is_modified` first)."""

    @abstractmethod
    def open(self, path: Path) -> OpenDecision:
        """Open ``path`` under the one-context-per-process rule: a file of another
        lock hash returns a ``relaunch`` decision. In background mode such a file
        does not stay open; in the GUI the user is offered the relaunch."""

    @abstractmethod
    def save(self, path: Path | None = None) -> Path:
        """Save (as ``path`` when given); the context is stamped in the file."""


class Progress:
    """A progress report, from :meth:`DccUI.progress`."""

    def update(self, done: int | None = None, message: str = "") -> None:  # noqa: B027 - optional
        """``done`` steps of ``total`` (or a message only)."""


class DccUI(Service):
    """Talking to the artist in the DCC's own UI."""

    @abstractmethod
    def notify(self, message: str, level: Level = "info") -> None: ...

    @abstractmethod
    def progress(self, title: str, total: int | None = None) -> AbstractContextManager[Progress]: ...

    @abstractmethod
    def ask(
        self,
        form: type[M],
        *,
        title: str,
        values: M | Mapping[str, Any] | None = None,
        on_done: Callable[[M | None], None],
    ) -> None:
        """Show ``form`` (a pydantic model of supported fields, see
        :func:`form_fields`) prefilled with ``values``; ``on_done`` gets the
        validated model, or None when cancelled. Background mode: ``on_done``
        is called at once when ``values`` are complete, otherwise
        :class:`InputRequired` is raised."""


# -- forms -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FormField:
    """One field of an ``ask`` form, as an integration draws it."""

    name: str
    kind: Literal["bool", "int", "float", "str", "choice", "path"]
    label: str
    hint: str = ""
    default: Any = None
    required: bool = False
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[tuple[str, str], ...] = field(default=())  # (value, label)


def _label(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def _unwrap_optional(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def form_fields(form: type[BaseModel]) -> list[FormField]:
    """The fields of ``form`` in the supported subset; raises
    :class:`UnsupportedField` naming the first field outside it."""
    out: list[FormField] = []
    for name, info in form.model_fields.items():
        annotation = _unwrap_optional(info.annotation)
        required = info.is_required()
        default = None if required else info.get_default(call_default_factory=True)
        common = {
            "name": name,
            "label": info.title or _label(name),
            "hint": info.description or "",
            "default": default.value if isinstance(default, enum.Enum) else default,
            "required": required,
        }
        if annotation is bool:
            out.append(FormField(kind="bool", **common))
        elif annotation in (int, float):
            low = high = None
            for meta in info.metadata:
                low = getattr(meta, "ge", None) if getattr(meta, "ge", None) is not None else low
                low = getattr(meta, "gt", None) if getattr(meta, "gt", None) is not None else low
                high = getattr(meta, "le", None) if getattr(meta, "le", None) is not None else high
                high = getattr(meta, "lt", None) if getattr(meta, "lt", None) is not None else high
            kind = "int" if annotation is int else "float"
            out.append(FormField(kind=kind, minimum=low, maximum=high, **common))  # type: ignore[arg-type]
        elif annotation is str:
            out.append(FormField(kind="str", **common))
        elif annotation is Path or (isinstance(annotation, type) and issubclass(annotation, Path)):
            out.append(FormField(kind="path", **{**common, "default": str(default) if default else ""}))
        elif get_origin(annotation) is Literal and all(isinstance(v, str) for v in get_args(annotation)):
            choices = tuple((v, _label(v)) for v in get_args(annotation))
            out.append(FormField(kind="choice", choices=choices, **common))
        elif isinstance(annotation, type) and issubclass(annotation, enum.Enum):
            choices = tuple((str(m.value), _label(m.name)) for m in annotation)
            out.append(FormField(kind="choice", choices=choices, **common))
        else:
            raise UnsupportedField(
                f"{form.__name__}.{name}: {annotation!r} is not supported in a DCC form "
                "(use bool, int, float, str, Literal or Enum of strings, or Path)"
            )
    return out


def form_values(form: type[M], values: M | Mapping[str, Any] | None, *, title: str) -> M:
    """``values`` as a validated ``form``; raises :class:`InputRequired` naming
    the required fields still missing (other errors stay ``ValidationError``)."""
    if isinstance(values, form):
        return values
    data = dict(values or {})
    try:
        return form.model_validate(data)
    except ValidationError as e:
        missing = [str(err["loc"][0]) for err in e.errors() if err["type"] == "missing" and err["loc"]]
        if missing and len(missing) == len(e.errors()):
            raise InputRequired(title, missing) from None
        raise


# -- the headless implementation ---------------------------------------------------------------


def _line(marker: str, data: Mapping[str, Any]) -> None:
    print(marker + json.dumps(dict(data), default=str), flush=True)


class _LineProgress(Progress):
    def __init__(self, title: str, total: int | None) -> None:
        self.title = title
        self.total = total

    def update(self, done: int | None = None, message: str = "") -> None:
        _line(PROGRESS_MARKER, {"title": self.title, "done": done, "total": self.total, "message": message})


class HeadlessUI(DccUI):
    """Background and script mode: JSON lines on the output, never a prompt."""

    def notify(self, message: str, level: Level = "info") -> None:
        _line(NOTIFY_MARKER, {"level": level, "message": message})
        if level != "info":
            print(f"TGZR {level}: {message}", file=sys.stderr, flush=True)

    @contextmanager
    def _progress(self, title: str, total: int | None) -> Iterator[Progress]:
        report = _LineProgress(title, total)
        _line(PROGRESS_MARKER, {"title": title, "done": 0, "total": total, "message": "started"})
        try:
            yield report
        finally:
            _line(PROGRESS_MARKER, {"title": title, "done": total, "total": total, "message": "ended"})

    def progress(self, title: str, total: int | None = None) -> AbstractContextManager[Progress]:
        return self._progress(title, total)

    def ask(
        self,
        form: type[M],
        *,
        title: str,
        values: M | Mapping[str, Any] | None = None,
        on_done: Callable[[M | None], None],
    ) -> None:
        form_fields(form)  # the same subset as in the GUI
        on_done(form_values(form, values, title=title))


HEADLESS_UI = ServicePackage(
    "tgzr.dcc.core.headless_ui",
    provides=(Provide(DccUI, HeadlessUI, ServicePriority.DEFAULT),),
    runtimes=("script",),
)
