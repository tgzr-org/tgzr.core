"""Blender's ``WorkFiles`` and ``DccUI`` (V3-D53), the integration's defaults.

The integration module declares them in ``PROVIDES`` at ``DEFAULT`` priority;
a studio replaces one at ``PROD``. ``bpy`` is imported when a method runs, so
the launcher probe can import ``tgzr.dcc.blender`` (its launcher) without Blender.

* :class:`BlenderWorkFiles`: ``bpy.data.filepath``, ``is_dirty``,
  ``read_homefile``, ``open_mainfile`` (the add-on's ``load_post`` applies the
  one-context-per-process rule; in background mode a file of another lock
  hash is closed again), ``save_mainfile`` / ``save_as_mainfile`` (the add-on's
  ``save_pre`` stamps the context).
* :class:`BlenderUI`: in background mode, :class:`~tgzr.dcc.core.services.HeadlessUI`;
  in the GUI a popup for ``notify``, the window manager's progress for
  ``progress``, and for ``ask`` an operator built from the form
  (:func:`ask_operator`) shown with ``invoke_props_dialog``.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel
from tgzr.dcc.core.runtime import OpenDecision
from tgzr.dcc.core.services import (
    DccUI,
    FormField,
    HeadlessUI,
    Level,
    Progress,
    WorkFiles,
    form_fields,
    form_values,
)

__all__ = ["BlenderUI", "BlenderWorkFiles", "ask_operator"]

M = TypeVar("M", bound=BaseModel)

_ICONS = {"info": "INFO", "warning": "ERROR", "error": "CANCEL"}
_COUNTER = itertools.count(1)


def _bpy() -> Any:
    import bpy  # pyright: ignore[reportMissingImports]

    return bpy


def _window_override() -> Any:
    bpy = _bpy()
    windows = bpy.context.window_manager.windows
    return bpy.context.temp_override(window=windows[0]) if windows else None


class BlenderWorkFiles(WorkFiles):
    def current(self) -> Path | None:
        path = _bpy().data.filepath
        return Path(path) if path else None

    def is_modified(self) -> bool:
        """Blender's ``bpy.data.is_dirty``. In background mode Blender has no undo
        stack: it marks changes only after an undo push and saving does not clear
        the mark (checked on 5.3), so only the GUI's answer is meaningful."""
        return bool(_bpy().data.is_dirty)

    def new(self) -> None:
        _bpy().ops.wm.read_homefile(use_empty=True)

    def open(self, path: Path) -> OpenDecision:
        from . import integration

        bpy = _bpy()
        bpy.ops.wm.open_mainfile(filepath=str(path))
        decision = integration.check_open_file()
        if decision.offers_relaunch and bpy.app.background:
            bpy.ops.wm.read_homefile(use_empty=True)  # batch code must not work on it here
        return decision

    def save(self, path: Path | None = None) -> Path:
        bpy = _bpy()
        if path is not None:
            bpy.ops.wm.save_as_mainfile(filepath=str(path))
        elif bpy.data.filepath:
            bpy.ops.wm.save_mainfile()
        else:
            raise ValueError("this file was never saved: give save() a path")
        return Path(bpy.data.filepath)


class _WindowProgress(Progress):
    def __init__(self, total: int | None) -> None:
        self.total = total

    def update(self, done: int | None = None, message: str = "") -> None:
        if done is not None:
            _bpy().context.window_manager.progress_update(done)


def _prop(f: FormField) -> Any:
    props = _bpy().props
    common: dict[str, Any] = {"name": f.label, "description": f.hint}
    if f.kind == "bool":
        return props.BoolProperty(default=bool(f.default), **common)
    if f.kind in ("int", "float"):
        bounds = {}
        if f.minimum is not None:
            bounds["min"] = f.minimum if f.kind == "float" else int(f.minimum)
        if f.maximum is not None:
            bounds["max"] = f.maximum if f.kind == "float" else int(f.maximum)
        make = props.IntProperty if f.kind == "int" else props.FloatProperty
        default = f.default if f.default is not None else (bounds.get("min") or 0)
        return make(default=int(default) if f.kind == "int" else float(default), **bounds, **common)
    if f.kind == "choice":
        items = [(v, label, "") for v, label in f.choices]
        default = str(f.default) if f.default is not None else items[0][0]
        return props.EnumProperty(items=items, default=default, **common)
    subtype = "FILE_PATH" if f.kind == "path" else "NONE"
    return props.StringProperty(default=str(f.default or ""), subtype=subtype, **common)


def ask_operator(
    form: type[M],
    *,
    title: str,
    values: M | Mapping[str, Any] | None,
    on_done: Callable[[M | None], None],
) -> tuple[type[Any], str]:
    """A registered operator whose properties are ``form``'s fields (prefilled
    with ``values``): its ``execute`` validates them and calls ``on_done``; its
    ``invoke`` shows the dialog; ``cancel`` calls ``on_done(None)``. It
    unregisters itself once answered. Returns the class and its ``bl_idname``."""
    bpy = _bpy()
    fields = form_fields(form)
    prefill = values.model_dump(mode="json") if isinstance(values, BaseModel) else dict(values or {})
    number = next(_COUNTER)
    idname = f"tgzr.ask_{number}"

    def done(result: M | None) -> None:
        def later() -> None:
            if getattr(cls, "is_registered", False):
                bpy.utils.unregister_class(cls)
            return None

        bpy.app.timers.register(later, first_interval=0.1)
        on_done(result)

    def invoke(self: Any, context: Any, _event: Any) -> set[str]:
        for f in fields:
            if f.name in prefill and prefill[f.name] is not None:
                setattr(self, f.name, prefill[f.name] if f.kind != "path" else str(prefill[f.name]))
        return context.window_manager.invoke_props_dialog(self, title=title)

    def execute(self: Any, _context: Any) -> set[str]:
        data: dict[str, Any] = {}
        for f in fields:
            value = getattr(self, f.name)
            if f.kind == "str" and not value and f.required:
                continue  # missing: reported by the validation
            data[f.name] = value
        on_finish(form_values(form, data, title=title))
        return {"FINISHED"}

    def cancel(self: Any, _context: Any) -> None:
        on_finish(None)

    answered: list[bool] = []

    def on_finish(result: M | None) -> None:
        if not answered:
            answered.append(True)
            done(result)

    annotations = {f.name: _prop(f) for f in fields}
    cls = type(
        f"TGZR_OT_ask_{number}",
        (bpy.types.Operator,),
        {
            "bl_idname": idname,
            "bl_label": title,
            "bl_options": {"INTERNAL"},
            "__annotations__": annotations,
            "invoke": invoke,
            "execute": execute,
            "cancel": cancel,
        },
    )
    bpy.utils.register_class(cls)
    return cls, idname


class BlenderUI(DccUI):
    def _headless(self) -> HeadlessUI | None:
        return HeadlessUI(self.provider) if _bpy().app.background else None

    def notify(self, message: str, level: Level = "info") -> None:
        headless = self._headless()
        if headless is not None:
            headless.notify(message, level)
            return
        bpy = _bpy()
        print(f"TGZR {level}: {message}", flush=True)
        override = _window_override()
        if override is None:
            return

        def draw(menu: Any, _context: Any) -> None:
            menu.layout.label(text=message)

        with override:
            bpy.context.window_manager.popup_menu(draw, title="TGZR", icon=_ICONS[level])

    @contextmanager
    def _progress(self, total: int | None) -> Iterator[Progress]:
        wm = _bpy().context.window_manager
        wm.progress_begin(0, total or 100)
        try:
            yield _WindowProgress(total)
        finally:
            wm.progress_end()

    def progress(self, title: str, total: int | None = None) -> AbstractContextManager[Progress]:
        headless = self._headless()
        if headless is not None:
            return headless.progress(title, total)
        return self._progress(total)

    def ask(
        self,
        form: type[M],
        *,
        title: str,
        values: M | Mapping[str, Any] | None = None,
        on_done: Callable[[M | None], None],
    ) -> None:
        headless = self._headless()
        if headless is not None:
            headless.ask(form, title=title, values=values, on_done=on_done)
            return
        _cls, idname = ask_operator(form, title=title, values=values, on_done=on_done)
        bpy = _bpy()
        group, name = idname.split(".")
        operator = getattr(getattr(bpy.ops, group), name)
        override = _window_override()
        if override is None:
            raise RuntimeError("no Blender window to ask in")
        with override:
            operator("INVOKE_DEFAULT")
