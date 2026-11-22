"""Plugins discovered through entry points.

A host declares a plugin type and a manager for one entry-point group::

    # host package
    class Exporter(Plugin):
        def export(self, path): ...

    class ExporterManager(PluginManager[Exporter]):
        EP_GROUP = "acme.exporters"

    exporters = ExporterManager().get_plugins()

A plugin package points an entry point of that group at any of:

* a plugin instance (``acme_png:exporter``),
* a plugin subclass, instantiated without arguments (``acme_png:PngExporter``),
* a list, tuple or set of these,
* a callable returning one of the above (``acme_png:make_exporters``)::

    [project.entry-points."acme.exporters"]
    png = "acme_png:PngExporter"

After loading, each plugin knows where it came from (:attr:`Plugin.plugin_origin`:
group, entry point, distribution, version). A plugin that fails to load,
resolve or validate is kept aside as a :class:`BrokenPlugin` with a reason; it
never stops the others unless the manager is :attr:`~PluginManager.strict`.

Every manager instance registers itself in :class:`PluginManagerRegistry`, whose
:meth:`~PluginManagerRegistry.report` lists every group, plugin and failure of
the process as plain data.
"""

from __future__ import annotations

import enum
import inspect
import logging
import weakref
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, distributions, entry_points
from typing import Any, ClassVar, Generic, TypeVar, get_args, get_origin

from packaging.utils import canonicalize_name

log = logging.getLogger(__name__)

__all__ = [
    "AmbiguousPlugin",
    "BrokenPlugin",
    "BrokenStage",
    "ManagerReport",
    "Plugin",
    "PluginInfo",
    "PluginLoadError",
    "PluginManager",
    "PluginManagerRegistry",
    "PluginNotFound",
    "PluginOrigin",
    "PluginRefused",
    "distributions_providing",
]


class PluginRefused(Exception):
    """Raised by :meth:`PluginManager.validate` to refuse a plugin; the message is the reason."""


class PluginNotFound(LookupError):
    pass


class AmbiguousPlugin(LookupError):
    pass


class PluginLoadError(Exception):
    """A :attr:`~PluginManager.strict` manager found broken plugins."""

    def __init__(self, group: str, broken: Iterable[BrokenPlugin]):
        self.group = group
        self.broken = tuple(broken)
        lines = "\n".join(f"  {b.origin.entry_point}: {b.stage} failed: {b.reason}" for b in self.broken)
        super().__init__(f"{len(self.broken)} broken {group!r} plugin(s):\n{lines}")


@dataclass(frozen=True)
class PluginOrigin:
    group: str
    entry_point: str  # "name = module:attr"
    distribution: str | None
    version: str | None

    @classmethod
    def from_entry_point(cls, ep: EntryPoint, group: str) -> PluginOrigin:
        d = ep.dist
        name = d.metadata["Name"] if d is not None else None
        return cls(group, f"{ep.name} = {ep.value}", name, d.version if d is not None else None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "entry_point": self.entry_point,
            "distribution": self.distribution,
            "version": self.version,
        }


@dataclass(frozen=True)
class PluginInfo:
    name: str
    type_name: str
    cls: str  # "module.QualName"
    origin: PluginOrigin | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type_name": self.type_name,
            "cls": self.cls,
            "origin": self.origin.to_dict() if self.origin else None,
        }


class BrokenStage(enum.StrEnum):
    LOAD = "load"  # importing the entry point
    RESOLVE = "resolve"  # turning its value into plugins
    VALIDATE = "validate"  # duplicate name or PluginManager.validate


@dataclass(frozen=True)
class BrokenPlugin:
    origin: PluginOrigin
    stage: BrokenStage
    reason: str
    plugin_name: str | None = None  # set when the failure concerns one resolved plugin
    error: BaseException | None = field(default=None, compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "origin": self.origin.to_dict(),
            "stage": str(self.stage),
            "reason": self.reason,
            "plugin_name": self.plugin_name,
        }


class Plugin:
    """Base class of a plugin type.

    Subclasses are free to define ``__init__`` (dataclasses work). A plugin
    subclass given directly as an entry point value is instantiated without
    arguments; override :meth:`PluginManager._instantiate_plugin_type` to
    change that.
    """

    # Set by the manager that loaded it; None for a plugin built by hand.
    plugin_origin: PluginOrigin | None = None

    @classmethod
    def plugin_type_name(cls) -> str:
        return cls.__name__

    def plugin_name(self) -> str:
        """Unique within a manager. Override when one class provides several plugins."""
        return f"{type(self).__module__}.{type(self).__qualname__}"

    def plugin_info(self) -> PluginInfo:
        cls = type(self)
        return PluginInfo(
            self.plugin_name(), self.plugin_type_name(), f"{cls.__module__}.{cls.__qualname__}", self.plugin_origin
        )


PluginType = TypeVar("PluginType", bound=Plugin)
T = TypeVar("T", bound=Plugin)


@dataclass(frozen=True)
class ManagerReport:
    group: str
    plugin_type: str
    manager: str
    has_loaded: bool
    plugins: tuple[PluginInfo, ...]
    broken: tuple[BrokenPlugin, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "group": self.group,
            "plugin_type": self.plugin_type,
            "manager": self.manager,
            "has_loaded": self.has_loaded,
            "plugins": [p.to_dict() for p in self.plugins],
            "broken": [b.to_dict() for b in self.broken],
        }


class PluginManagerRegistry:
    """Every live :class:`PluginManager` of the process, for inspection and reports."""

    _PLUGIN_MANAGERS: ClassVar[weakref.WeakSet[PluginManager[Any]]] = weakref.WeakSet()

    @classmethod
    def register(cls, plugin_manager: PluginManager[Any]) -> None:
        cls._PLUGIN_MANAGERS.add(plugin_manager)

    @classmethod
    def get_plugin_managers(cls) -> list[PluginManager[Any]]:
        return sorted(cls._PLUGIN_MANAGERS, key=lambda m: (m.EP_GROUP, type(m).__qualname__))

    @classmethod
    def report(cls, load: bool = False) -> list[ManagerReport]:
        """One report per manager. ``load`` loads the managers that have not loaded yet."""
        return [m.report(load=load) for m in cls.get_plugin_managers()]


def _managed_type(cls: type) -> type[Plugin] | None:
    for klass in cls.__mro__:
        for base in klass.__dict__.get("__orig_bases__", ()):
            origin = get_origin(base)
            if isinstance(origin, type) and issubclass(origin, PluginManager):
                args = get_args(base)
                if args and isinstance(args[0], type) and issubclass(args[0], Plugin):
                    return args[0]
    return None


def _reason(err: BaseException) -> str:
    return str(err) if isinstance(err, PluginRefused) else f"{type(err).__name__}: {err}"


class PluginManager(Generic[PluginType]):
    """Loads the plugins of one entry-point group.

    Subclass with ``PluginManager[YourPluginType]`` and set :attr:`EP_GROUP`.
    The plugin type can also be set explicitly with :attr:`plugin_type`.

    ``eps`` replaces the installed entry points (tests, embedding).
    """

    EP_GROUP: ClassVar[str]
    plugin_type: ClassVar[type[Plugin]]
    # Raise PluginLoadError when any plugin is broken, instead of keeping it aside.
    strict: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "plugin_type" not in cls.__dict__:
            found = _managed_type(cls)
            if found is not None:
                cls.plugin_type = found

    def __init__(self, eps: Iterable[EntryPoint] | None = None):
        cls = type(self)
        if not getattr(cls, "EP_GROUP", None):
            raise TypeError(f"{cls.__qualname__} must set EP_GROUP")
        if getattr(cls, "plugin_type", None) is None:
            raise TypeError(
                f"{cls.__qualname__} has no plugin type: subclass PluginManager[YourPlugin] or set plugin_type"
            )
        self._eps = list(eps) if eps is not None else None
        self._loaded: tuple[PluginType, ...] = ()
        self._broken: tuple[BrokenPlugin, ...] = ()
        self._has_loaded = False
        PluginManagerRegistry.register(self)

    @classmethod
    def managed_plugin_type(cls) -> type[PluginType]:
        return cls.plugin_type  # type: ignore[return-value]

    # -- hooks ------------------------------------------------------------

    def _instantiate_plugin_type(self, plugin_cls: type[PluginType]) -> PluginType:
        """Build a plugin from a class given as an entry point value."""
        return plugin_cls()

    def validate(self, plugin: PluginType) -> None:
        """Raise :class:`PluginRefused` to refuse ``plugin``. Runs before the duplicate-name check."""

    # -- loading ----------------------------------------------------------

    def _entry_points(self) -> list[EntryPoint]:
        if self._eps is not None:
            return self._eps
        return list(entry_points(group=self.EP_GROUP))

    def _resolve(self, value: Any, allow_call: bool = True) -> list[PluginType]:
        ptype = self.plugin_type
        if isinstance(value, ptype):
            return [value]  # type: ignore[list-item]
        if inspect.isclass(value):
            if issubclass(value, ptype):
                return [self._instantiate_plugin_type(value)]  # type: ignore[arg-type]
            raise TypeError(f"{value.__qualname__} is not a {ptype.__name__} subclass")
        if isinstance(value, (list, tuple, set, frozenset)):
            return [p for item in value for p in self._resolve(item, allow_call)]
        if callable(value) and allow_call:
            try:
                result = value()
            except Exception as e:
                raise RuntimeError(f"calling {getattr(value, '__qualname__', value)!r} failed: {_reason(e)}") from e
            return self._resolve(result, allow_call=False)
        raise TypeError(
            f"expected a {ptype.__name__}, a {ptype.__name__} subclass, a list of these"
            f"{', or a callable returning one' if allow_call else ''}; got {type(value).__name__}"
        )

    def load(self) -> None:
        """(Re)load every plugin. Raises :class:`PluginLoadError` only when :attr:`strict`."""
        loaded: list[PluginType] = []
        broken: list[BrokenPlugin] = []
        seen: dict[str, PluginOrigin] = {}

        def fail(origin: PluginOrigin, stage: BrokenStage, err: BaseException, name: str | None = None) -> None:
            b = BrokenPlugin(origin, stage, _reason(err), name, err)
            broken.append(b)
            log.warning(
                "%s plugin %s: %s failed: %s",
                self.EP_GROUP,
                origin.entry_point,
                stage,
                b.reason,
                exc_info=not isinstance(err, PluginRefused),
            )

        for ep in sorted(self._entry_points(), key=lambda e: (e.name, e.value)):
            origin = PluginOrigin.from_entry_point(ep, self.EP_GROUP)
            log.debug("loading %s plugin %s", self.EP_GROUP, origin.entry_point)
            try:
                value = ep.load()
            except Exception as e:
                fail(origin, BrokenStage.LOAD, e)
                continue
            try:
                plugins = self._resolve(value)
            except Exception as e:
                fail(origin, BrokenStage.RESOLVE, e)
                continue
            for plugin in plugins:
                # object.__setattr__ also works on frozen dataclasses.
                object.__setattr__(plugin, "plugin_origin", origin)
                name = None
                try:
                    name = plugin.plugin_name()
                    self.validate(plugin)
                    if name in seen:
                        raise PluginRefused(f"plugin name {name!r} already provided by {seen[name].entry_point}")
                except Exception as e:
                    fail(origin, BrokenStage.VALIDATE, e, name)
                    continue
                seen[name] = origin
                loaded.append(plugin)

        self._loaded, self._broken, self._has_loaded = tuple(loaded), tuple(broken), True
        if self.strict and broken:
            raise PluginLoadError(self.EP_GROUP, broken)

    def _ensure_loaded(self, force_reload: bool) -> None:
        if force_reload or not self._has_loaded:
            self.load()

    # -- queries ----------------------------------------------------------

    def get_plugins(self, force_reload: bool = False) -> tuple[PluginType, ...]:
        self._ensure_loaded(force_reload)
        return self._loaded

    def get_broken_plugins(self, force_reload: bool = False) -> tuple[BrokenPlugin, ...]:
        self._ensure_loaded(force_reload)
        return self._broken

    def _context(self) -> str:
        names = [p.plugin_name() for p in self._loaded]
        broken = [f"{b.origin.entry_point} ({b.reason})" for b in self._broken]
        return f"(plugins: {names}, broken: {broken})"

    def get_plugin(self, plugin_name: str) -> PluginType:
        for plugin in self.get_plugins():
            if plugin.plugin_name() == plugin_name:
                return plugin
        raise PluginNotFound(f"No {self.plugin_type.plugin_type_name()} plugin named {plugin_name!r} {self._context()}")

    def get_single_plugin(self) -> PluginType:
        plugins = self.get_plugins()
        if len(plugins) != 1:
            exc = PluginNotFound if not plugins else AmbiguousPlugin
            raise exc(
                f"Expected exactly one {self.plugin_type.plugin_type_name()} plugin, "
                f"found {len(plugins)} {self._context()}"
            )
        return plugins[0]

    def find_plugins(self, plugin_cls: type[T], raise_not_found: bool = True) -> list[T]:
        found = [p for p in self.get_plugins() if isinstance(p, plugin_cls)]
        if not found and raise_not_found:
            raise PluginNotFound(f"No plugin of type {plugin_cls.__name__} {self._context()}")
        return found

    def find_single_plugin(self, plugin_cls: type[T], raise_not_found: bool = True) -> T | None:
        found = self.find_plugins(plugin_cls, raise_not_found)
        if len(found) > 1:
            raise AmbiguousPlugin(f"More than one plugin of type {plugin_cls.__name__} {self._context()}")
        return found[0] if found else None

    def report(self, load: bool = False) -> ManagerReport:
        if load:
            self._ensure_loaded(False)
        return ManagerReport(
            group=self.EP_GROUP,
            plugin_type=f"{self.plugin_type.__module__}.{self.plugin_type.__qualname__}",
            manager=f"{type(self).__module__}.{type(self).__qualname__}",
            has_loaded=self._has_loaded,
            plugins=tuple(p.plugin_info() for p in self._loaded),
            broken=self._broken,
        )


def distributions_providing(group: str) -> dict[str, str]:
    """Installed distributions declaring an entry point in ``group``: canonical name -> version."""
    found: dict[str, str] = {}
    for d in distributions():
        name = d.metadata["Name"]
        if name and any(ep.group == group for ep in d.entry_points):
            found[canonicalize_name(name)] = d.version
    return found
