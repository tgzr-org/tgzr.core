"""A uv project: a folder with ``pyproject.toml``, ``uv.lock`` and ``.venv``.

:class:`UVProject` creates, reads, edits, locks, syncs and runs one. Every uv
command streams its output to the ``on_event`` callback (see
:func:`~tgzr.libs.package_management.uv.stream`) and raises
:class:`ProjectError` with uv's message when it fails.

The project's own ``[tool.uv]`` settings (indexes, find-links, sources) are
what uv uses, so commands are never run with ``--no-config``. User-level uv
configuration (``~/.config/uv/uv.toml``) still applies, as it does for a
``uv sync`` typed by hand in the folder.
"""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from collections.abc import Sequence
from pathlib import Path

from packaging.utils import canonicalize_name
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from tgzr.libs.package_management.project import ProjectSnapshot
from tgzr.libs.package_management.pyproject import PyProject, dump
from tgzr.libs.package_management.uv import UvCallback, UvEvent, UvEventKind, UvResult, stream, uv_executable
from tgzr.libs.package_management.venv import pip_list, venv_python

PYPROJECT = "pyproject.toml"
LOCK = "uv.lock"
VENV = ".venv"


class ProjectError(Exception):
    """A uv command failed, or the project files are not usable."""

    def __init__(self, message: str, result: UvResult | None = None):
        super().__init__(message)
        self.result = result


class PackageChange(BaseModel):
    """A distribution installed, removed or reinstalled by a sync."""

    model_config = ConfigDict(extra="ignore")

    name: str
    version: str
    action: str  # uv's words: "installed", "uninstalled", "reinstalled", ...


class SyncReport(BaseModel):
    """What a sync did. From uv's JSON report when uv gave one
    (``from_json``), else from its text output."""

    model_config = ConfigDict(extra="ignore")

    changes: list[PackageChange] = Field(default_factory=list)
    lock_action: str | None = None  # "create", "update", "use", ...
    python: str | None = None  # the environment's interpreter
    from_json: bool = False

    @property
    def installed(self) -> dict[str, str]:
        """Distributions installed or reinstalled: name -> version."""
        return {c.name: c.version for c in self.changes if c.action != "uninstalled"}

    @property
    def uninstalled(self) -> dict[str, str]:
        """Distributions removed (an upgrade's old version included): name -> version."""
        return {c.name: c.version for c in self.changes if c.action == "uninstalled"}


def _report_from_json(stdout: str) -> SyncReport | None:
    try:
        data = json.loads(stdout)
        sync = data.get("sync") or {}
        return SyncReport(
            changes=[PackageChange.model_validate(c) for c in sync.get("changes") or []],
            lock_action=(data.get("lock") or {}).get("action"),
            python=((sync.get("environment") or {}).get("python") or {}).get("path"),
            from_json=True,
        )
    except (ValueError, AttributeError, TypeError, ValidationError):
        return None  # the preview schema changed: use the text output


def _report_from_events(events: Sequence[UvEvent]) -> SyncReport:
    actions = {"+": "installed", "-": "uninstalled", "~": "reinstalled"}
    changes = []
    for e in events:
        if e.kind is not UvEventKind.CHANGE:
            continue
        sign, _, spec = e.line.strip().partition(" ")
        name, _, version = spec.partition("==")
        changes.append(PackageChange(name=name, version=version.split(" ")[0], action=actions.get(sign, sign)))
    return SyncReport(changes=changes)


class UVProject:
    """The uv project in folder ``path``.

    ``on_event`` gets every line of output of every uv command run for this
    project, in reader threads (a GUI must hand them over to its own loop).
    """

    def __init__(self, path: Path, *, on_event: UvCallback | None = None) -> None:
        self.path = Path(path).absolute()
        self.on_event = on_event

    def __repr__(self) -> str:
        return f"UVProject({str(self.path)!r})"

    # -- files -------------------------------------------------------------------------

    @property
    def pyproject_path(self) -> Path:
        return self.path / PYPROJECT

    @property
    def lock_path(self) -> Path:
        return self.path / LOCK

    @property
    def venv_path(self) -> Path:
        return self.path / VENV

    @property
    def python(self) -> Path:
        """The interpreter of the project's environment (may not exist yet)."""
        return venv_python(self.venv_path)

    def exists(self) -> bool:
        return self.pyproject_path.is_file()

    @classmethod
    def create(
        cls,
        path: Path,
        pyproject: PyProject,
        *,
        python: str | Path | None = None,
        on_event: UvCallback | None = None,
    ) -> UVProject:
        """Write ``pyproject`` in ``path`` (created; it must not hold a
        project already). With ``python`` (an interpreter path or a version
        uv can find), also create the environment for it, so later syncs
        use it. Nothing is installed: call :meth:`sync`."""
        project = cls(path, on_event=on_event)
        if project.exists():
            raise ProjectError(f"{project.pyproject_path} already exists")
        project.path.mkdir(parents=True, exist_ok=True)
        project.save(pyproject)
        if python is not None:
            project._uv("venv", str(project.venv_path), "--python", str(python), what="uv venv")
        return project

    def load(self) -> PyProject:
        """The current ``pyproject.toml``."""
        try:
            return PyProject.read(self.pyproject_path)
        except FileNotFoundError as e:
            raise ProjectError(f"{self.path} is not a uv project (no {PYPROJECT})") from e
        except (ValueError, ValidationError) as e:
            raise ProjectError(f"{self.pyproject_path} is not valid: {e}") from e

    def save(self, pyproject: PyProject) -> None:
        """Write ``pyproject``, merged into the current file so hand-written
        comments and formatting stay. Atomic. Does not lock or sync."""
        existing = self.pyproject_path.read_text(encoding="utf-8") if self.exists() else None
        _write_text(self.pyproject_path, dump(pyproject, existing))

    def python_version(self) -> str | None:
        """The Python version of the environment (from ``pyvenv.cfg``), if any."""
        try:
            text = (self.venv_path / "pyvenv.cfg").read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in ("version_info", "version"):
                return value.strip()
        return None

    def snapshot(self) -> ProjectSnapshot:
        """The project files as they are now; ``restore()`` puts them back."""
        return ProjectSnapshot(self.path)

    # -- uv commands -------------------------------------------------------------------

    def lock(self, *, upgrade: bool = False, upgrade_packages: Sequence[str] = ()) -> None:
        """Resolve ``pyproject.toml`` into ``uv.lock``, without installing."""
        self._uv("lock", *_upgrade_args(upgrade, upgrade_packages), what="uv lock")

    def sync(
        self,
        *,
        frozen: bool = False,
        locked: bool = False,
        upgrade: bool = False,
        upgrade_packages: Sequence[str] = (),
    ) -> SyncReport:
        """Make the environment match the project: lock (unless ``frozen``:
        install ``uv.lock`` as it is; ``locked``: fail if it is out of date),
        then install and remove what differs."""
        args = ["--output-format", "json"]
        if frozen:
            args.append("--frozen")
        if locked:
            args.append("--locked")
        args += _upgrade_args(upgrade, upgrade_packages)
        events: list[UvEvent] = []
        res = self._uv("sync", *args, what="uv sync", stdout_events=False, collect=events)
        return _report_from_json(res.stdout) or _report_from_events(events)

    def add(
        self,
        requirements: Sequence[str],
        *,
        editable: bool = False,
        index: str | None = None,
        group: str | None = None,
        upgrade_packages: Sequence[str] = (),
        sync: bool = True,
    ) -> None:
        """``uv add``: add ``requirements`` to ``pyproject.toml``, lock and
        (unless ``sync`` is false) install. On a failed resolution nothing
        changes."""
        args = list(requirements)
        if editable:
            args.append("--editable")
        if index:
            args += ["--index", index]
        if group:
            args += ["--group", group]
        args += _upgrade_args(False, upgrade_packages)
        if not sync:
            args.append("--no-sync")
        self._uv("add", *args, what="uv add")

    def remove(self, names: Sequence[str], *, group: str | None = None, sync: bool = True) -> None:
        """``uv remove``: drop ``names`` from ``pyproject.toml``, lock and
        (unless ``sync`` is false) uninstall."""
        args = list(names)
        if group:
            args += ["--group", group]
        if not sync:
            args.append("--no-sync")
        self._uv("remove", *args, what="uv remove")

    def run(self, argv: Sequence[str], *, sync: bool = False, check: bool = True) -> UvResult:
        """Run ``argv`` in the environment (``uv run``). The environment is
        used as it is unless ``sync``. With ``check``, a non-zero exit raises
        :class:`ProjectError`."""
        args = [] if sync else ["--no-sync"]
        res = self._uv("run", *args, "--", *argv, what=f"uv run {' '.join(argv)}", check=check)
        return res

    # -- state -------------------------------------------------------------------------

    def locked(self) -> dict[str, str]:
        """The locked distributions (canonical name -> version), the
        project itself excluded. Empty without a lock file."""
        try:
            data = tomllib.loads(self.lock_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except tomllib.TOMLDecodeError as e:
            raise ProjectError(f"{self.lock_path} is not valid TOML: {e}") from e
        out = {}
        for pkg in data.get("package", []):
            source = pkg.get("source") or {}
            if source.get("virtual") == "." or source.get("editable") == ".":
                continue
            if "name" in pkg and "version" in pkg:
                out[canonicalize_name(pkg["name"])] = pkg["version"]
        return out

    def installed(self) -> dict[str, str]:
        """The distributions in the environment (canonical name -> version)."""
        if not self.python.exists():
            return {}
        return pip_list(self.python)

    # -- internals ---------------------------------------------------------------------

    def _uv(
        self,
        command: str,
        *args: str,
        what: str,
        stdout_events: bool = True,
        check: bool = True,
        collect: list[UvEvent] | None = None,
    ) -> UvResult:
        def on_event(event: UvEvent) -> None:
            if collect is not None:
                collect.append(event)
            if self.on_event is not None:
                self.on_event(event)

        cmd = [uv_executable(), command, "--project", str(self.path), "--color", "never", *args]
        if command == "venv":
            cmd = [uv_executable(), "venv", *args, "--color", "never"]
        # The caller's own venv (VIRTUAL_ENV) is not this project's: uv would
        # only warn that it ignores it.
        res = stream(cmd, self.path, on_event=on_event, stdout_events=stdout_events, env={"VIRTUAL_ENV": None})
        if check and not res.ok:
            raise ProjectError(f"{what} failed: {res.error_message()}", res)
        return res


def _upgrade_args(upgrade: bool, packages: Sequence[str]) -> list[str]:
    args = ["--upgrade"] if upgrade else []
    for p in packages:
        args += ["--upgrade-package", p]
    return args


def _write_text(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
