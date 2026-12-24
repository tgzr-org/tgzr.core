"""Actions (V3-D58, ``V3/actions.md``): commands contributed into the contexts host apps declare.

A **host app** declares an action context, part of its public API, and places it in a page::

    detail = app.action_context("detail_pane", kind="toolbar", item=EntityRef, title="Entity details")

    @app.page("/")
    def browse() -> None:
        ActionBar(detail, item=lambda: state.current)

An **action** comes from a NiceApp (``@app.action``) or from an **action package** (entry point
group :data:`ACTIONS_GROUP`, no app)::

    @action("assign_task", title="Assign a task", icon="assignment_ind",
            contexts=["entity_browser.*"], item=EntityRef, entity_types=("shot",), modules=["tasks"])
    async def assign_task(ctx: ActionCtx) -> ActionResult | None:
        values = await ctx.ask(AssignForm, title="Assign")
        if values is None:
            return None
        ...
        return ActionResult.notify("Assigned")

    package = ActionPackage("studio_tasks", actions=[assign_task], client_api=">=4,<5")

The host renders actions from their metadata (title, icon, tooltip, group, order); only the
``widget`` kind calls an action's ``render``. Matching is declarative (context names or globs,
item type, entity types, selection, org modules), then ``when``; ``enabled`` may grey an action
out with a reason. Errors never break a page: they are logged, counted per action and shown on
Manage's Actions page; a failed run also shows a toast. Each user switches actions off there.
"""

from __future__ import annotations

import fnmatch
import inspect
import logging
import re
import weakref
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from importlib.metadata import EntryPoint, entry_points
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from nicegui import background_tasks, ui
from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.apps import AppContext

__all__ = [
    "ACTIONS_GROUP",
    "Action",
    "ActionBar",
    "ActionContextInfo",
    "ActionContextMenu",
    "ActionCtx",
    "ActionMenu",
    "ActionPackage",
    "ActionRegistry",
    "ActionResult",
    "ActionSlot",
    "ActionStats",
    "action",
    "has_actions",
    "has_candidates",
    "run_action",
]

log = logging.getLogger("tgzr.edge.nice_client.actions")

ACTIONS_GROUP = "tgzr.edge.actions"
Kind = Literal["menu", "toolbar", "widget"]
Selection = Literal["none", "one", "many", "any"]
NotifyType = Literal["positive", "negative", "warning", "info", "ongoing"]
KINDS: tuple[str, ...] = ("menu", "toolbar", "widget")
CONTEXT_SELECTIONS: tuple[str, ...] = ("none", "one", "many")
ACTION_SELECTIONS: tuple[str, ...] = ("none", "one", "many", "any")
_NAME = re.compile(r"^[a-z][a-z0-9_-]*$")
M = TypeVar("M", bound=BaseModel)
F = TypeVar("F", bound=Callable[..., Any])


class ActionDefinitionError(ValueError):
    """An action or a context declared wrong (a developer error, raised at declaration)."""


def _check_name(what: str, name: str) -> str:
    if not _NAME.match(name):
        raise ActionDefinitionError(f"{what} {name!r}: lowercase letters, digits, '_' or '-', starting with a letter")
    return name


# -- declarations ----------------------------------------------------------------------------


@dataclass(frozen=True)
class ActionContextInfo:
    """A place in a host app's page where actions render (``<app>.<name>``)."""

    app: str
    name: str
    kind: str = "toolbar"
    item: type | None = None
    selection: str = "none"
    title: str = ""
    description: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.app}.{self.name}"

    def __post_init__(self) -> None:
        _check_name("action context", self.name)
        if self.kind not in KINDS:
            raise ActionDefinitionError(f"action context {self.name!r}: kind {self.kind!r} is not one of {KINDS}")
        if self.selection not in CONTEXT_SELECTIONS:
            raise ActionDefinitionError(
                f"action context {self.name!r}: selection {self.selection!r} is not one of {CONTEXT_SELECTIONS}"
            )


@dataclass(frozen=True)
class Action:
    """An action: metadata, where it applies, and what it does (see the module docstring)."""

    id: str
    title: str
    execute: Callable[[ActionCtx], Any] | None
    icon: str = ""
    tooltip: str = ""
    contexts: tuple[str, ...] = ("*",)
    item: type | None = None
    entity_types: tuple[str, ...] = ()
    selection: str = "any"
    modules: tuple[str, ...] = ()
    group: str = ""
    order: int = 100
    when: Callable[[ActionCtx], bool] | None = None
    enabled: Callable[[ActionCtx], bool | str] | None = None
    render: Callable[[ActionCtx], Any] | None = None  # the ``widget`` kind only
    provider: str = ""  # the app or action package; set when registered

    @property
    def full_id(self) -> str:
        return f"{self.provider}.{self.id}" if self.provider else self.id

    def __post_init__(self) -> None:
        _check_name("action", self.id)
        if self.selection not in ACTION_SELECTIONS:
            raise ActionDefinitionError(
                f"action {self.id!r}: selection {self.selection!r} is not one of {ACTION_SELECTIONS}"
            )
        if self.execute is None and self.render is None:
            raise ActionDefinitionError(f"action {self.id!r}: give an execute function, or render for a widget")
        if not self.contexts:
            raise ActionDefinitionError(f"action {self.id!r}: contexts is empty")
        from tgzr.libs.package_management.org_modules import parse_module_spec

        for spec in self.modules:
            parse_module_spec(spec)  # raises ValueError for a bad spec


def make_action(id: str, fn: Callable[..., Any], **meta: Any) -> Action:
    """Build an :class:`Action` around ``fn`` (``execute``, or ``render`` with ``widget=True``)."""
    widget = meta.pop("widget", False)
    for key in ("contexts", "entity_types", "modules"):
        if key in meta and isinstance(meta[key], str):
            meta[key] = (meta[key],)
        if key in meta:
            meta[key] = tuple(meta[key])
    if widget:
        return Action(id=id, execute=None, render=fn, **meta)
    return Action(id=id, execute=fn, **meta)


def action(
    id: str,
    *,
    title: str,
    icon: str = "",
    tooltip: str = "",
    contexts: Sequence[str] | str = ("*",),
    item: type | None = None,
    entity_types: Sequence[str] = (),
    selection: Selection = "any",
    modules: Sequence[str] = (),
    group: str = "",
    order: int = 100,
    when: Callable[[ActionCtx], bool] | None = None,
    enabled: Callable[[ActionCtx], bool | str] | None = None,
    widget: bool = False,
) -> Callable[[Callable[..., Any]], Action]:
    """Declare an action for an :class:`ActionPackage`: the decorated function becomes its
    ``execute`` (or its ``render`` with ``widget=True``); returns the :class:`Action`."""

    def decorate(fn: Callable[..., Any]) -> Action:
        return make_action(
            id,
            fn,
            title=title,
            icon=icon,
            tooltip=tooltip,
            contexts=contexts,
            item=item,
            entity_types=entity_types,
            selection=selection,
            modules=modules,
            group=group,
            order=order,
            when=when,
            enabled=enabled,
            widget=widget,
        )

    return decorate


@dataclass(frozen=True)
class ActionPackage:
    """What a ``tgzr.edge.actions`` entry point gives: actions without an app."""

    name: str
    actions: Sequence[Action] = ()
    client_api: str = ">=4,<5"
    title: str = ""

    def bound(self) -> list[Action]:
        return [replace(a, provider=self.name) for a in self.actions]


# -- running ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ActionResult:
    """What the client does after an action ran."""

    navigate_to: str | None = None
    reload: bool = False  # refresh the current page
    actions_only: bool = False  # re-render the page's action contexts
    message: str | None = None
    message_type: NotifyType = "positive"

    @classmethod
    def navigate(cls, url: str, *, notify: str | None = None) -> ActionResult:
        return cls(navigate_to=url, message=notify)

    @classmethod
    def refresh_page(cls, *, notify: str | None = None) -> ActionResult:
        return cls(reload=True, message=notify)

    @classmethod
    def refresh_actions(cls, *, notify: str | None = None) -> ActionResult:
        return cls(actions_only=True, message=notify)

    @classmethod
    def notify(cls, text: str, type: NotifyType = "positive") -> ActionResult:
        return cls(message=text, message_type=type)


class _Progress:
    def __init__(self, note: Any, title: str, total: int | None) -> None:
        self.note, self.title, self.total = note, title, total

    def update(self, done: int, message: str = "") -> None:
        if self.note is None:
            return
        count = f" {done}/{self.total}" if self.total else ""
        self.note.message = f"{self.title}{count}" + (f": {message}" if message else "")


class ActionCtx:
    """What an action gets: the app context, the context it runs in, the item and the selection."""

    def __init__(
        self,
        app: AppContext | None,
        context: ActionContextInfo,
        item: Any = None,
        selection: Sequence[Any] = (),
        *,
        answers: dict[type, Any] | None = None,
    ) -> None:
        self.app = app
        self.context = context
        self.item = item
        self.selection = list(selection)
        self._answers = answers  # tests: run_action answers ask() without a dialog

    async def ask(
        self, model: type[M], *, title: str = "", values: M | None = None, submit_label: str = "OK"
    ) -> M | None:
        """A dialog for ``model`` (prefilled with ``values``): the validated model, or None when
        cancelled. Same field conventions as ``tgzr.libs.app_ui``'s ``ask`` (V3-D53)."""
        if self._answers is not None:
            if model not in self._answers:
                raise LookupError(f"run_action: no answer for {model.__name__}")
            return self._answers[model]
        from tgzr.libs.nice.controls.pydantic_ui.views import PydanticDialog

        dialog = PydanticDialog(values if values is not None else model, title=title or None, submit_label=submit_label)
        try:
            dialog.open()
            return await dialog
        finally:
            dialog.delete()

    @contextmanager
    def progress(self, title: str, total: int | None = None) -> Iterator[_Progress]:
        """A notification with a spinner while long work runs; ``update(done, message)``."""
        note = None if self._answers is not None else ui.notification(title, spinner=True, timeout=None)
        try:
            yield _Progress(note, title, total)
        finally:
            if note is not None:
                note.dismiss()


@dataclass
class ActionStats:
    errors: int = 0
    last_error: str = ""
    runs: int = 0


@dataclass
class ActionRegistry:
    """Every context and action of the loaded apps and action packages (``manager.actions``)."""

    manager: NiceAppManager
    packages: dict[str, ActionPackage] = field(default_factory=dict[str, ActionPackage])
    refused_packages: dict[str, str] = field(default_factory=dict[str, str])  # name -> reason
    stats: dict[str, ActionStats] = field(default_factory=dict[str, ActionStats])
    # The ids the user switched off (the manage app's ``actions`` user document); set by manage.
    disabled_ids: Callable[[], set[str]] = field(default=lambda: set())
    _elements: weakref.WeakSet[Any] = field(default_factory=weakref.WeakSet, repr=False)
    # The elements waiting for the org's modules: one read for all of them (a page of rows,
    # each with its menu, would otherwise read them once per row).
    _waiting_modules: weakref.WeakSet[Any] = field(default_factory=weakref.WeakSet, repr=False)
    _reading_modules: bool = field(default=False, repr=False)

    # -- what is installed -------------------------------------------------------------

    def contexts(self) -> dict[str, ActionContextInfo]:
        return {c.full_name: c for app in self.manager.apps for c in app.action_contexts.values()}

    def context(self, name: str) -> ActionContextInfo:
        found = self.contexts().get(name)
        if found is None:
            raise LookupError(f"no action context {name!r} (an app declares it with app.action_context)")
        return found

    def actions(self) -> list[Action]:
        from_apps = [replace(a, provider=app.name) for app in self.manager.apps for a in app.actions.values()]
        return from_apps + [a for p in self.packages.values() for a in p.bound()]

    def get(self, full_id: str) -> Action:
        found = next((a for a in self.actions() if a.full_id == full_id), None)
        if found is None:
            raise LookupError(f"no action {full_id!r}")
        return found

    def targets(self, a: Action) -> list[str]:
        """The installed contexts ``a`` names (none: a typo, or its host app is missing)."""
        return [n for n in self.contexts() if any(fnmatch.fnmatchcase(n, p) for p in a.contexts)]

    def stat(self, a: Action) -> ActionStats:
        return self.stats.setdefault(a.full_id, ActionStats())

    def record_error(self, a: Action, where: str, e: BaseException) -> None:
        s = self.stat(a)
        s.errors += 1
        s.last_error = f"{where}: {type(e).__name__}: {e}"
        # A warning: a contributed package failed, not the client (counted, shown on Manage).
        log.warning("action %s failed (%s): %s", a.full_id, where, e, exc_info=e)

    # -- loading action packages ------------------------------------------------------

    def load_packages(
        self, eps: Iterable[EntryPoint] | None = None, given: Sequence[ActionPackage] | None = None
    ) -> None:
        """The ``tgzr.edge.actions`` entry points (or ``given``, tests): refused ones are kept
        with their reason (Manage's Plugins page); a bad package never stops the client."""
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
        from packaging.version import Version
        from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION

        found: list[tuple[str, Any]] = []
        if given is not None:
            found = [(p.name, p) for p in given]
        else:
            for ep in eps if eps is not None else entry_points(group=ACTIONS_GROUP):
                try:
                    found.append((ep.name, ep.load()))
                except Exception as e:  # noqa: BLE001
                    self.refused_packages[ep.name] = f"import failed: {type(e).__name__}: {e}"
        apps = {a.name for a in self.manager.apps}
        for name, obj in found:
            if callable(obj) and not isinstance(obj, ActionPackage):
                try:
                    obj = obj()
                except Exception as e:  # noqa: BLE001
                    self.refused_packages[name] = f"failed: {type(e).__name__}: {e}"
                    continue
            if not isinstance(obj, ActionPackage):
                self.refused_packages[name] = f"gives a {type(obj).__name__}, not an ActionPackage"
                continue
            try:
                supported = SpecifierSet(obj.client_api)
            except InvalidSpecifier:
                self.refused_packages[obj.name] = f"invalid client_api {obj.client_api!r}"
                continue
            if Version(CLIENT_API_VERSION) not in supported:
                self.refused_packages[obj.name] = (
                    f"supports client API {obj.client_api}, this client provides {CLIENT_API_VERSION}"
                )
                continue
            if obj.name in apps or obj.name in self.packages:
                self.refused_packages[obj.name] = f"the name {obj.name!r} is already an app's or a package's"
                continue
            ids = [a.id for a in obj.actions]
            if len(ids) != len(set(ids)):
                self.refused_packages[obj.name] = "two actions have the same id"
                continue
            self.packages[obj.name] = obj

    # -- matching -----------------------------------------------------------------------

    def _org_modules(self) -> dict[str, str] | None:
        """The org's modules if known now (never blocks a render)."""
        runtime = self.manager.runtime
        cached = getattr(runtime, "_org_modules", None) if runtime is not None else None
        return cached[1] if cached else None

    def candidates(self, context: ActionContextInfo) -> list[Action]:
        """The actions that may apply in ``context`` (static rules), switched on, in order."""
        off = self._disabled()
        out = []
        for a in self.actions():
            if a.full_id in off or not any(fnmatch.fnmatchcase(context.full_name, p) for p in a.contexts):
                continue
            if (context.kind == "widget") != (a.render is not None):
                continue
            if a.item is not None and (context.item is None or not issubclass(context.item, a.item)):
                continue
            if a.selection in ("one", "many") and context.selection == "none":
                continue
            out.append(a)
        # Groups by their highest order (higher first), ties by name; then the group's actions.
        top: dict[str, int] = {}
        for a in out:
            top[a.group] = max(top.get(a.group, a.order), a.order)
        return sorted(out, key=lambda a: (-top[a.group], a.group, -a.order, a.full_id))

    def _disabled(self) -> set[str]:
        try:
            return set(self.disabled_ids())
        except Exception:  # noqa: BLE001 - a damaged document: everything on
            log.exception("cannot read the switched-off actions")
            return set()

    def applies(self, a: Action, ctx: ActionCtx) -> bool:
        """The dynamic rules: the item, the entity types, the selection, the org's modules, ``when``."""
        if a.item is not None and ctx.item is None:
            return False
        if a.entity_types and getattr(ctx.item, "type", None) not in a.entity_types:
            return False
        n = len(ctx.selection)
        if (a.selection == "one" and n != 1) or (a.selection == "many" and n < 1):
            return False
        if a.modules:
            modules = self._org_modules()
            if modules is None:
                return False  # not known yet: the element asks the org, then renders again
            from tgzr.libs.package_management.org_modules import unmet_modules

            if unmet_modules(a.modules, modules):
                return False
        if a.when is not None:
            try:
                return bool(a.when(ctx))
            except Exception as e:  # noqa: BLE001
                self.record_error(a, "when", e)
                return False
        return True

    def state(self, a: Action, ctx: ActionCtx) -> bool | str:
        """True, or a reason (str) to show it greyed out; False greys it out without one."""
        if a.enabled is None:
            return True
        try:
            return a.enabled(ctx)
        except Exception as e:  # noqa: BLE001
            self.record_error(a, "enabled", e)
            return "unavailable (an error)"

    def needs_modules(self, actions: Iterable[Action]) -> bool:
        return any(a.modules for a in actions) and self._org_modules() is None

    # -- running ------------------------------------------------------------------------

    async def run(self, a: Action, ctx: ActionCtx) -> ActionResult | None:
        """Execute ``a``; an exception is recorded and told (a toast), never raised."""
        self.stat(a).runs += 1
        try:
            result = a.execute(ctx) if a.execute is not None else None
            if inspect.isawaitable(result):
                result = await result
        except Exception as e:  # noqa: BLE001
            self.record_error(a, "execute", e)
            if ctx._answers is None:
                ui.notify(f"{a.title} failed: {e}", type="negative", multi_line=True)
            return None
        if result is not None and not isinstance(result, ActionResult):
            self.record_error(a, "execute", TypeError(f"returned a {type(result).__name__}, not an ActionResult"))
            return None
        return result

    def apply(self, result: ActionResult | None) -> None:
        """Do what an action asked, in the current page."""
        if result is None:
            return
        if result.message:
            ui.notify(result.message, type=result.message_type)
        if result.navigate_to:
            ui.navigate.to(result.navigate_to)
        elif result.reload:
            ui.navigate.reload()
        elif result.actions_only:
            self.refresh_elements()

    def track(self, element: Any) -> None:
        self._elements.add(element)

    def refresh_elements(self) -> None:
        """Re-render the action elements of the current page."""
        try:
            client = ui.context.client
        except RuntimeError:
            client = None
        for element in list(self._elements):
            if client is None or getattr(element, "client", None) is client:
                element.refresh()


async def run_action(
    manager: NiceAppManager,
    full_id: str,
    *,
    context: str,
    item: Any = None,
    selection: Sequence[Any] = (),
    answers: dict[type, Any] | None = None,
) -> ActionResult | None:
    """Tests: run an action as if picked in ``context``, ``ask`` answered from ``answers``
    (model class -> value; None for a cancel). Errors are recorded, not raised."""
    registry: ActionRegistry = manager.actions
    a = registry.get(full_id)
    info = registry.context(context)
    ctx = ActionCtx(
        _app_context(registry, info.app), info, item, selection, answers=answers if answers is not None else {}
    )
    return await registry.run(a, ctx)


# -- elements --------------------------------------------------------------------------------


def _value(v: Any) -> Any:
    return v() if callable(v) else v


class _ActionElement:
    """Shared by the elements: resolves the context, builds each action's ``ActionCtx``."""

    def _init_actions(self, context: ActionContextInfo | str, item: Any, selection: Any) -> None:
        self._context_ref = context
        self._item = item
        self._selection = selection

    def _registry(self) -> ActionRegistry | None:
        from tgzr.edge.nice_client.runtime import ClientRuntime  # noqa: F401 - the type of manager.runtime

        info = self._context_ref if isinstance(self._context_ref, ActionContextInfo) else None
        app_name = info.app if info is not None else str(self._context_ref).split(".", 1)[0]
        manager = _manager_for(app_name)
        return manager.actions if manager is not None else None

    def _info(self, registry: ActionRegistry) -> ActionContextInfo:
        if isinstance(self._context_ref, ActionContextInfo):
            return self._context_ref
        return registry.context(str(self._context_ref))

    def _matches(self) -> tuple[ActionRegistry | None, list[tuple[Action, ActionCtx]]]:
        registry = self._registry()
        if registry is None:
            return None, []
        info = self._info(registry)
        item, selection = _value(self._item), list(_value(self._selection) or ())
        app_ctx = _app_context(registry, info.app)
        candidates = registry.candidates(info)
        if registry.needs_modules(candidates):
            self._fetch_modules(registry)
        out = []
        for a in candidates:
            ctx = ActionCtx(app_ctx, info, item, selection)
            if registry.applies(a, ctx):
                out.append((a, ctx))
        return registry, out

    def _fetch_modules(self, registry: ActionRegistry) -> None:
        """Read the org's modules once for every element waiting for them, then draw those
        again (the actions needing modules stay hidden meanwhile)."""
        runtime = registry.manager.runtime
        if runtime is None or not hasattr(self, "refresh"):
            return
        registry._waiting_modules.add(self)
        if registry._reading_modules:
            return
        registry._reading_modules = True

        async def fetch() -> None:
            from tgzr.edge.nice_client.runtime import io

            try:
                await io(runtime.read_org_modules)
            except Exception:  # noqa: BLE001 - offline, signed out: the actions needing modules stay hidden
                log.info("cannot read the org's modules for the actions", exc_info=True)
                registry._waiting_modules.clear()
                return
            finally:
                registry._reading_modules = False
            waiting = list(registry._waiting_modules)
            registry._waiting_modules.clear()
            for element in waiting:
                if not getattr(element, "is_deleted", False):
                    element.refresh()

        background_tasks.create(fetch(), name="tgzr-actions-modules")

    def _click(self, registry: ActionRegistry, a: Action, ctx: ActionCtx) -> Callable[[], Any]:
        async def clicked() -> None:
            registry.apply(await registry.run(a, ctx))

        return clicked


def _manager_for(app_name: str) -> NiceAppManager | None:
    """The manager of the client running this page (one per process)."""
    from tgzr.edge.nice_client import app_manager

    return app_manager.CURRENT


def _app_context(registry: ActionRegistry, app_name: str) -> AppContext | None:
    try:
        app = registry.manager.get_app(app_name)
    except LookupError:
        return None
    return app._context


class ActionBar(ui.row, _ActionElement):
    """A toolbar context: a button per action (greyed out with its reason when disabled)."""

    def __init__(self, context: ActionContextInfo | str, *, item: Any = None, selection: Any = ()) -> None:
        super().__init__(wrap=True)
        self.classes("items-center gap-1")
        self._init_actions(context, item, selection)
        self.refresh()

    def refresh(self) -> None:
        self.clear()
        registry, matches = self._matches()
        if registry is None:
            return
        registry.track(self)
        with self:
            for a, ctx in matches:
                state = registry.state(a, ctx)
                with ui.button(on_click=self._click(registry, a, ctx)).props("outline dense") as b:
                    icon = ui.icon(a.icon or "bolt").classes("on-left")  # "bolt": as in menus
                    ui.label(a.title)
                b.mark(f"action-{a.full_id}")
                # On the icon only, as in menus: over the whole button it hides what is below.
                tip = state if isinstance(state, str) else a.tooltip
                if tip:
                    icon.tooltip(tip)
                if state is not True:
                    b.disable()


class _Also(_ActionElement):
    """Another context shown in the same menu (``ActionMenu(..., also=...)``)."""

    def __init__(self, context: ActionContextInfo | str, item: Any, menu: _MenuItems) -> None:
        self._init_actions(context, item, ())
        self._menu = menu

    def refresh(self) -> None:
        """The org's modules came (an action of this context needed them): the menu again."""
        if not getattr(self._menu, "is_deleted", False):
            self._menu.refresh()


class _MenuItems(_ActionElement):
    """One menu item per action, groups separated (marker ``action-menu-<id>``: a toolbar of
    the same page keeps ``action-<id>``); then the actions of each ``also`` context, after a
    separator."""

    _also: tuple[_Also, ...] = ()

    def refresh(self) -> None:
        self.clear()  # type: ignore[attr-defined]
        registry, matches = self._matches()
        if registry is None:
            return
        registry.track(self)
        sections = [matches, *(also._matches()[1] for also in self._also)]
        with self:  # type: ignore[attr-defined]
            if not any(sections):
                ui.menu_item("No actions").props("disable").mark("actions-none")
            group: Any = None
            for n, a, ctx in [(n, a, ctx) for n, section in enumerate(sections) for a, ctx in section]:
                if group is not None and (n, a.group) != group:
                    ui.separator()
                group = (n, a.group)
                state = registry.state(a, ctx)
                with ui.menu_item(on_click=self._click(registry, a, ctx)).mark(f"action-menu-{a.full_id}") as m:
                    with ui.item_section().props("avatar"):
                        icon = ui.icon(a.icon or "bolt")
                    with ui.item_section():
                        ui.item_label(a.title)
                    # On the icon only: over the whole item it covers the items below it.
                    tip = state if isinstance(state, str) else a.tooltip
                    if tip:
                        icon.tooltip(tip)
                if state is not True:
                    m.props("disable")


class ActionMenu(ui.menu, _MenuItems):
    """A menu context opened by its parent element (a button): ``with ui.button(icon="more_vert"):
    ActionMenu(context, item=...)``. ``also``: other ``(context, item)`` whose actions follow
    in the same menu (a member's menu, then its entity's: actions written for an entity)."""

    def __init__(
        self,
        context: ActionContextInfo | str,
        *,
        item: Any = None,
        selection: Any = (),
        also: Sequence[tuple[ActionContextInfo | str, Any]] = (),
    ) -> None:
        super().__init__()
        self._init_actions(context, item, selection)
        self._also = tuple(_Also(c, i, self) for c, i in also)
        self.refresh()


class ActionContextMenu(ui.context_menu, _MenuItems):
    """A menu context opened by a right click on its parent element (a row). ``also``: as
    :class:`ActionMenu`'s (client API 3.5)."""

    def __init__(
        self,
        context: ActionContextInfo | str,
        *,
        item: Any = None,
        selection: Any = (),
        also: Sequence[tuple[ActionContextInfo | str, Any]] = (),
    ) -> None:
        super().__init__()
        self._init_actions(context, item, selection)
        self._also = tuple(_Also(c, i, self) for c, i in also)
        self.refresh()


class ActionSlot(ui.column, _ActionElement):
    """A widget context: each action renders its own widget (an error leaves a small mark)."""

    def __init__(self, context: ActionContextInfo | str, *, item: Any = None, selection: Any = ()) -> None:
        super().__init__()
        self.classes("gap-2")
        self._init_actions(context, item, selection)
        self.refresh()

    def refresh(self) -> None:
        self.clear()
        registry, matches = self._matches()
        if registry is None:
            return
        registry.track(self)
        with self:
            for a, ctx in matches:
                with ui.element("div").mark(f"action-{a.full_id}"):
                    try:
                        assert a.render is not None
                        a.render(ctx)
                    except Exception as e:  # noqa: BLE001
                        registry.record_error(a, "render", e)
                        ui.icon("error_outline", color="negative").tooltip(f"{a.title}: {type(e).__name__}: {e}")


def has_actions(context: ActionContextInfo | str, *, item: Any = None, selection: Any = ()) -> bool:
    """True when at least one action applies (a host may skip its ⋮ button otherwise)."""
    probe = _ActionElement()
    probe._init_actions(context, item, selection)
    return bool(probe._matches()[1])


def has_candidates(context: ActionContextInfo) -> bool:
    """True when an installed, switched-on action may apply in ``context`` (static rules only,
    no item): a host with many rows adds per-row menus only then."""
    manager = _manager_for(context.app)
    return manager is not None and bool(manager.actions.candidates(context))
