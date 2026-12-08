"""The native app plugin contract (V3-D61).

A plugin is a :class:`NativeApp` subclass named by an entry point in the group
:data:`PLUGINS_GROUP` (``tgzr.native_apps``)::

    [project.entry-points."tgzr.native_apps"]
    krita = "studio_krita:Krita"

    class Krita(NativeApp):
        name = "krita"
        title = "Krita"
        extensions = (".kra",)

A basic plugin only names its app: Native Apps runs the executable configured on the computer
with the files and the environment variables of the entity's settings. A plugin may also:

- list the **versions** it supports, each with its Python version (``versions``; None for an
  app without Python): the settings then choose one, and Python packages can be installed;
- **find installs** on the computer (``find_installs``), so it runs unconfigured (a farm node);
- add the packages it needs inside the app (``runtime_requirements``);
- say how to start the app (``launch``): its argv and environment variables;
- run an **entry** (``runs_entries``): a function of the environment, called once the app
  started (``TGZR_NATIVE_APP_ENTRY``); in the background the app then exits with its code.

Plugins never import a UI toolkit: the farm and scripts load them too.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import ClassVar

from packaging.version import InvalidVersion, Version
from tgzr.orgs.contract.cascading import EnvVarOps

__all__ = [
    "PLUGINS_GROUP",
    "AmbiguousApp",
    "BrokenPlugin",
    "Install",
    "LaunchRequest",
    "LaunchSpec",
    "NativeApp",
    "NativeAppError",
    "NoAppFor",
    "NotConfigured",
    "NotInstalled",
    "UnknownApp",
    "UnsupportedVersion",
    "load_plugins",
]

PLUGINS_GROUP = "tgzr.native_apps"

_log = logging.getLogger(__name__)


class NativeAppError(Exception):
    """A native app cannot run; ``str(e)`` says what to install or configure."""


class UnknownApp(NativeAppError):
    pass


class NotConfigured(NativeAppError):
    pass


class NotInstalled(NativeAppError):
    pass


class UnsupportedVersion(NativeAppError):
    pass


class NoAppFor(NativeAppError):
    pass


class AmbiguousApp(NativeAppError):
    """Several installed apps open the file and the settings do not choose one."""

    def __init__(self, message: str, candidates: Sequence[str]) -> None:
        super().__init__(message)
        self.candidates = list(candidates)


@dataclass(frozen=True)
class Install:
    """An install a plugin found: its version and executable."""

    version: str | None
    executable: Path


@dataclass(frozen=True)
class LaunchRequest:
    """What :meth:`NativeApp.launch` starts: the version and executable chosen, the files,
    the environment folder (``site``: the Python packages, installed with ``--target``;
    None when nothing is installed), whether the run has no window, and the entry to call
    (``package.module:function``, only for plugins with ``runs_entries``; it is also in the
    run's ``TGZR_NATIVE_APP_ENTRY``)."""

    version: str | None
    executable: Path
    files: tuple[str, ...] = ()
    background: bool = False
    site: Path | None = None
    entry: str | None = None


@dataclass
class LaunchSpec:
    """How to start the app: its command, environment variable operations, folder."""

    argv: list[str]
    env: EnvVarOps = field(default_factory=EnvVarOps)
    cwd: str | None = None


class NativeApp:
    """A native app (see the module's documentation). Subclasses set the class attributes."""

    name: ClassVar[str] = ""  # the app's id in settings and configuration: lowercase
    title: ClassVar[str] = ""  # for people
    extensions: ClassVar[tuple[str, ...]] = ()  # the files it opens: (".blend",)
    versions: ClassVar[Mapping[str, str | None]] = {}  # supported version -> its Python version (or None)
    finds_installs: ClassVar[bool] = False  # True: find_installs is implemented
    runs_entries: ClassVar[bool] = False  # True: its startup code calls TGZR_NATIVE_APP_ENTRY

    # -- versions -----------------------------------------------------------------------

    def default_version(self) -> str | None:
        """The version run when the settings choose none: the highest supported."""
        if not self.versions:
            return None
        return max(self.versions, key=_version_key)

    def python_version(self, version: str | None) -> str | None:
        return self.versions.get(version) if version is not None else None

    def check_version(self, version: str | None) -> None:
        if not self.versions:
            if version is not None:
                raise UnsupportedVersion(f"{self.title} has no versions: the settings ask for {version}")
            return
        if version not in self.versions:
            known = ", ".join(sorted(self.versions, key=_version_key))
            raise UnsupportedVersion(
                f"{self.title} {version} is not supported by its plugin (supported: {known}); "
                "choose another version in the settings, or install a newer plugin"
            )

    # -- installs -----------------------------------------------------------------------

    def find_installs(self) -> list[Install]:
        """The installs on this computer (plugins with ``finds_installs``)."""
        return []

    def executable_of(self, configured: Path) -> Path:
        """The executable for a configured path (a plugin may accept an install folder)."""
        return configured

    # -- running ------------------------------------------------------------------------

    def runtime_requirements(self, version: str | None) -> list[str]:
        """Python packages the plugin needs inside the app (installed with the settings')."""
        return []

    def launch(self, request: LaunchRequest) -> LaunchSpec:
        """The command starting the app: by default the executable and the files."""
        return LaunchSpec(argv=[str(request.executable), *request.files])


def _version_key(v: str) -> tuple[int, Version | str]:
    try:
        return (1, Version(v))
    except InvalidVersion:
        return (0, v)


@dataclass(frozen=True)
class BrokenPlugin:
    """An entry point that did not load: its name and why."""

    entry_point: str
    error: str


def load_plugins() -> tuple[list[NativeApp], list[BrokenPlugin]]:
    """Every installed plugin (entry point group ``tgzr.native_apps``), by name; a plugin that
    fails to load, or reuses a name, is listed with its reason and the others still load."""
    apps: dict[str, NativeApp] = {}
    broken: list[BrokenPlugin] = []
    for ep in sorted(entry_points(group=PLUGINS_GROUP), key=lambda e: e.name):
        try:
            cls = ep.load()
            if not (isinstance(cls, type) and issubclass(cls, NativeApp)):
                raise TypeError(f"{ep.value} is not a NativeApp subclass")
            app = cls()
            if not app.name or not app.title:
                raise TypeError(f"{ep.value} has no name or title")
            if app.name in apps:
                raise TypeError(f"another plugin already provides {app.name!r}")
        except Exception as e:  # noqa: BLE001 - one broken plugin never hides the others
            _log.warning("native app plugin %s: %s", ep.name, e)
            broken.append(BrokenPlugin(ep.name, f"{type(e).__name__}: {e}"))
            continue
        apps[app.name] = app
    return sorted(apps.values(), key=lambda a: a.title.lower()), broken
