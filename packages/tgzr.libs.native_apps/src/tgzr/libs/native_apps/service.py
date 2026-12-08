"""Running native apps in an entity's context (V3-D61): :class:`NativeApps`.

One way to decide each thing:

- **the entity**: the caller gives it;
- **the version**: the entity's settings (``native_apps.settings``), else the plugin's default;
- **the executable**: this computer's configuration (``config.json``); a plugin that finds
  installs runs unconfigured with the install of that version;
- **the packages and variables**: the plugin's runtime requirements, then the settings'
  operations (``tgzr.orgs.contract.cascading``), resolved by this client;
- **editable packages**: this computer's configuration (a developer's checkouts), installed
  editable in every environment of the app built here; one replaces a required package of
  the same name. Runs with them say so (``TGZR_NATIVE_APP_EDITABLE``, the run's label);
- **the app opening a file**: the only installed plugin handling its extension; with several,
  the settings' ``extensions``, else the caller asks the user (:class:`AmbiguousApp`);
- **the caller's variables** (``env={"NAME": "value"}``): set last, over the settings'; never
  ``TGZR_*`` (Native Apps and the agent set those);
- **an entry** (``entry="package.module:function"``): the caller gives it; the app's startup
  code calls it (plugins with ``runs_entries``), from the run's environment. In the background
  the app exits with its code; the function may write its result to ``TGZR_RUN_RESULT``.

A run fails with what to install or configure (:class:`NativeAppError`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from tgzr.libs.package_management.resolve import Target
from tgzr.orgs.contract.cascading import EnvVarOps, RequirementOps
from tgzr.orgs.modules.native_apps import contract

from .config import ConfigFile
from .environments import Editable, EnvironmentFailed, Environments, Manifest, OpSource, Use, editable_package
from .plugin import (
    AmbiguousApp,
    Install,
    LaunchRequest,
    LaunchSpec,
    NativeApp,
    NativeAppError,
    NoAppFor,
    NotConfigured,
    NotInstalled,
    UnknownApp,
    load_plugins,
)

__all__ = [
    "EDITABLE_VAR",
    "ENTRY_VAR",
    "SITE_VAR",
    "NativeApps",
    "RunPlan",
    "Runner",
    "SettingsSource",
    "native_apps_folder",
]

SITE_VAR = "TGZR_NATIVE_APP_SITE"  # the environment folder, for the app's startup code
EDITABLE_VAR = "TGZR_NATIVE_APP_EDITABLE"  # the editable packages: name=folder, os.pathsep-separated
ENTRY_VAR = "TGZR_NATIVE_APP_ENTRY"  # the function the app's startup code calls: package.module:function

_ENTRY_RE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_][\w.]*$")


class Runner(Protocol):
    """Who starts the run: the agent (``tgzr.edge.agent.client.AgentClient``)."""

    def spawn(self, body: Mapping[str, Any]) -> dict[str, Any]: ...


class SettingsSource(Protocol):
    """Where the settings come from: an org session (``tgzr.orgs.connect.OrgSession``)."""

    def settings(self, ref: Any, entity_id: str | None = None) -> Any: ...

    def query(self, ref: Any, params: Any = None) -> Any: ...


@dataclass
class RunPlan:
    """Everything decided for a run, before it starts."""

    app: NativeApp
    entity_id: str
    version: str | None
    executable: Path
    files: tuple[str, ...]
    background: bool
    environment: Manifest | None
    spec: LaunchSpec
    env: EnvVarOps
    editable: dict[str, str] = field(default_factory=dict)  # name -> folder (this computer)
    entry: str | None = None

    def body(self, org: str) -> dict[str, Any]:
        """The agent's ``POST /spawn`` body."""
        label = {"app": self.app.title, "native_app": self.app.name}
        if self.version:
            label["version"] = self.version
        if self.files:
            label["files"] = ", ".join(Path(f).name for f in self.files)
        if self.editable:
            label["editable"] = ", ".join(sorted(self.editable))
        return {
            "org": org,
            "entity_id": self.entity_id,
            "argv": self.spec.argv,
            "env_ops": [op.model_dump() for op in self.env.root],
            "cwd": self.spec.cwd,
            "label": label,
            "background": self.background,
            "entry": self.entry,
        }


class NativeApps:
    """The native apps of one org on this computer. ``folder`` is Native Apps' folder in
    the home (``orgs/<org>/apps/native_apps``): its ``config.json`` and ``envs/``."""

    def __init__(
        self,
        org: str,
        folder: Path,
        *,
        session: SettingsSource,
        runner: Runner | None,
        plugins: Sequence[NativeApp] | None = None,
        indexes: Sequence[str] | None = None,
        find_links: Sequence[str] = (),
    ) -> None:
        self.org = org.rstrip("/")
        self.folder = folder
        self.session = session
        self.runner = runner
        self.config = ConfigFile(folder / "config.json")
        self.environments = Environments(folder / "envs", find_links=find_links)
        self.broken: list[Any] = []
        if plugins is None:
            loaded, self.broken = load_plugins()
            plugins = loaded
        self._apps = {a.name: a for a in plugins}
        self._indexes = list(indexes) if indexes is not None else None

    # -- plugins ----------------------------------------------------------------------------

    def apps(self) -> list[NativeApp]:
        return sorted(self._apps.values(), key=lambda a: a.title.lower())

    def app(self, name: str) -> NativeApp:
        app = self._apps.get(name)
        if app is None:
            known = ", ".join(sorted(self._apps)) or "none"
            raise UnknownApp(f"no native app {name!r} is installed (installed: {known}); install its plugin")
        return app

    def apps_for(self, path: str | Path) -> list[NativeApp]:
        ext = _extension(path)
        return [a for a in self.apps() if ext and ext in (e.lower() for e in a.extensions)]

    # -- deciding ---------------------------------------------------------------------------

    def settings(self, entity_id: str) -> contract.NativeAppsSettings:
        return self.session.settings(contract.settings, entity_id or None)

    def app_for(self, path: str | Path, entity_id: str) -> NativeApp:
        """The app opening ``path`` in ``entity_id``'s context."""
        ext = _extension(path)
        candidates = self.apps_for(path)
        if not candidates:
            raise NoAppFor(f"no installed native app opens {ext or Path(path).name} files")
        if len(candidates) == 1:
            return candidates[0]
        chosen = self.settings(entity_id).extensions.root.get(ext)
        names = [a.name for a in candidates]
        if chosen in names:
            return self._apps[chosen]
        raise AmbiguousApp(
            f"several native apps open {ext} files ({', '.join(a.title for a in candidates)}): choose one, "
            f"or set the app for {ext} in the native apps settings",
            names,
        )

    def executable(self, app: NativeApp, version: str | None) -> Path:
        """``app``'s executable for ``version`` on this computer."""
        entry = self.config.load().app(app.name)
        configured = (
            (entry.executables.get(version) if version is not None else None) if app.versions else entry.executable
        )
        what = f"{app.title} {version}" if version else app.title
        if configured:
            exe = app.executable_of(Path(configured))
            if not exe.exists():
                raise NotInstalled(
                    f"cannot run {what}: {exe} does not exist; fix its path in Native Apps > {app.title}"
                )
            return exe
        if app.finds_installs:
            found: list[Install] = [i for i in app.find_installs() if i.version == version]
            if found:
                return found[0].executable
            raise NotInstalled(
                f"cannot run {what}: not installed on this computer; install it, or set its executable "
                f"in Native Apps > {app.title}"
            )
        raise NotConfigured(f"cannot run {what}: not configured; set its executable in Native Apps > {app.title}")

    def plan(
        self,
        app_name: str,
        entity_id: str,
        files: Sequence[str] = (),
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> RunPlan:
        """Decide everything for a run (the environment is built here when missing). ``env``:
        the caller's variables, set after the settings' operations."""
        if not entity_id:
            raise ValueError("a native app runs in an entity's context: give the entity")
        caller = _caller_env(env)
        if entry is not None and not _ENTRY_RE.match(entry):
            raise ValueError(f"entry {entry!r}: expected 'package.module:function'")
        app = self.app(app_name)
        if entry is not None and not app.runs_entries:
            raise NativeAppError(f"cannot run the entry {entry} in {app.title}: its plugin does not run entries")
        settings = self.settings(entity_id)
        app_settings = settings.app(app.name)
        version = app_settings.version or app.default_version()
        app.check_version(version)
        exe = self.executable(app, version)
        editables = self.editables(app, version)
        environment = self._environment(app, version, entity_id, app_settings.requirements, editables)
        if entry is not None and environment is None:
            what = f"{app.title} {version}" if version else app.title
            raise NativeAppError(
                f"cannot run the entry {entry} in {what}: its environment is empty for this entity; "
                "add the entry's package to the app's requirements in the native apps settings"
            )
        site = self.environments.site(environment.key) if environment is not None else None
        spec = app.launch(
            LaunchRequest(
                version=version, executable=exe, files=tuple(files), background=background, site=site, entry=entry
            )
        )
        own = EnvVarOps.of(
            ("set", "TGZR_NATIVE_APP", app.name),
            *([("set", "TGZR_NATIVE_APP_VERSION", version)] if version else []),
            *([("set", SITE_VAR, str(site))] if site is not None else []),
            *([("set", EDITABLE_VAR, _editable_value(editables))] if editables else []),
            *([("set", ENTRY_VAR, entry)] if entry is not None else []),
        )
        ops = EnvVarOps.cascade(own, spec.env, settings.env, app_settings.env, caller)
        editable = {e.name: str(e.folder) for e in editables}
        return RunPlan(app, entity_id, version, exe, tuple(files), background, environment, spec, ops, editable, entry)

    def run(
        self,
        app_name: str,
        entity_id: str,
        files: Sequence[str] = (),
        *,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Start ``app_name`` in ``entity_id``'s context; the agent's run record. ``entry``
        (``package.module:function``, from the run's environment) is called once the app
        started; in the background the app then exits with its code (the record's
        ``result``: the file the function may write its result to). ``env``: variables for
        this run only, set over the settings' (never ``TGZR_*``)."""
        plan = self.plan(app_name, entity_id, files, background=background, entry=entry, env=env)
        if self.runner is None:
            raise NativeAppError("no TGZR agent to start the app (this process was not started by the agent)")
        return self.runner.spawn(plan.body(self.org))

    def open(
        self,
        path: str | Path,
        entity_id: str,
        *,
        app: str | None = None,
        background: bool = False,
        entry: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Open a file with its app (``app``: the user's choice after :class:`AmbiguousApp`)."""
        name = app or self.app_for(path, entity_id).name
        return self.run(name, entity_id, [str(path)], background=background, entry=entry, env=env)

    # -- environments -----------------------------------------------------------------------

    def editables(self, app: NativeApp, version: str | None = None) -> list[Editable]:
        """``app``'s editable packages on this computer (Native Apps > <app>)."""
        out: list[Editable] = []
        for folder in self.config.load().app(app.name).editable:
            try:
                out.append(editable_package(folder))
            except EnvironmentFailed as e:
                what = f"{app.title} {version}" if version else app.title
                raise NativeAppError(
                    f"cannot run {what}: {e}; fix or remove it in Native Apps > {app.title}, editable packages"
                ) from None
        return out

    def indexes(self) -> list[str]:
        """The org's publisher policy (V3-D26): the only indexes packages come from."""
        if self._indexes is None:
            from tgzr.orgs.contract.builtins import org as org_contract

            row = self.session.query(org_contract.publisher_policy, {})
            accepted = row.accepted if hasattr(row, "accepted") else dict(row["accepted"])
            self._indexes = list(dict.fromkeys(accepted.values()))
        return self._indexes

    def requirement_sources(self, app: NativeApp, version: str | None, entity_id: str) -> list[OpSource]:
        """The plugin's requirements, then each settings level's operations for ``app``."""
        out = [
            OpSource(level="plugin", label=f"{app.title} plugin", op="add", requirement=r)
            for r in app.runtime_requirements(version)
        ]
        from tgzr.orgs.contract.builtins import settings as settings_contract

        rows = self.session.query(
            settings_contract.settings_levels, {"entity_id": entity_id, "key": contract.settings.name}
        )
        for row in rows:
            values = row.values if hasattr(row, "values") else row["values"]
            level = row.level if hasattr(row, "level") else row.get("level")
            label = row.label if hasattr(row, "label") else row.get("label", "")
            entry = ((values or {}).get("apps") or {}).get(app.name) or {}
            for op in entry.get("requirements") or []:
                out.append(OpSource(level=level, label=label, op=op["op"], requirement=op["requirement"]))
        return out

    def _environment(
        self,
        app: NativeApp,
        version: str | None,
        entity_id: str,
        ops: RequirementOps,
        editables: Sequence[Editable] = (),
    ) -> Manifest | None:
        plugin = RequirementOps.of(*[("add", r) for r in app.runtime_requirements(version)])
        replaced = {e.name for e in editables}  # an editable package replaces the required one
        requirements = [
            r
            for r in RequirementOps.cascade(plugin, ops).apply()
            if canonicalize_name(Requirement(r).name) not in replaced
        ]
        if not requirements and not editables:
            return None
        python = app.python_version(version)
        what = f"{app.title} {version}" if version else app.title
        if python is None:
            if editables:
                raise NativeAppError(
                    f"{what} has no Python: editable packages ({', '.join(e.name for e in editables)}) cannot be "
                    f"installed; remove them in Native Apps > {app.title}"
                )
            raise NativeAppError(
                f"{what} has no Python: its packages ({', '.join(requirements)}) cannot be installed; "
                "remove them from the native apps settings"
            )
        target = Target(python, Target.current(python_version=python).python_platform)
        sources = self.requirement_sources(app, version, entity_id)
        sources += [
            OpSource(level="computer", label="this computer", op="editable", requirement=f"{e.name} @ {e.folder}")
            for e in editables
        ]
        return self.environments.ensure(
            requirements,
            target,
            self.indexes(),
            sources=sources,
            use=Use(entity_id=entity_id, app=app.name, version=version),
            editables=editables,
        )


def _editable_value(editables: Sequence[Editable]) -> str:
    return os.pathsep.join(f"{e.name}={e.folder}" for e in editables)


def _extension(path: str | Path) -> str:
    return Path(str(path)).suffix.lower()


def native_apps_folder(apps_dir: Path) -> Path:
    """Native Apps' folder among an org's app folders (``orgs/<org>/apps``)."""
    return apps_dir / "native_apps"


def _caller_env(env: Mapping[str, str] | None) -> EnvVarOps:
    """The caller's variables as ``set`` operations; ``TGZR_*`` names are refused."""
    ops: list[tuple[str, str, str]] = []
    for name, value in (env or {}).items():
        if not isinstance(name, str) or not name or "=" in name or "\0" in name:
            raise ValueError(f"env: {name!r} is not an environment variable name")
        if name.upper().startswith("TGZR_"):
            raise ValueError(
                f"env: {name} cannot be set by the caller (TGZR_ variables are set by Native Apps and the agent)"
            )
        if not isinstance(value, str):
            raise ValueError(f"env: {name}'s value must be a string, not {type(value).__name__}")
        ops.append(("set", name, value))
    return EnvVarOps.of(*ops)
