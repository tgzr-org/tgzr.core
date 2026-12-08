"""Python environments of native apps (V3-D61): built by the client from requirements.

An environment is a ``--target`` folder (``site/``) for one set of requirements, one Python
version and platform, and one list of indexes. It is keyed by them, so it is shared by every
entity and app asking for the same thing in this org, and reused until the requirements change
or someone updates it (resolved again: newer releases). Nothing is locked in the settings.

Each environment keeps a manifest: its requirements and the operations that produced them
(with the level each came from), the editable packages, the resolved packages, and who used it.

**Editable packages** are local project folders (a developer's checkout) installed editable
(``uv pip install -e``): the folder's code is used as it is at each start of the app. They
are part of the key with each one's ``pyproject.toml`` (its dependencies), so an environment
with editable packages is never shared with one without, and is rebuilt when they change.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from pydantic import BaseModel, Field
from tgzr.libs.package_management.resolve import ResolutionError, Target, index_args, resolve
from tgzr.libs.package_management.uv import run as run_uv
from tgzr.libs.package_management.uv import uv_executable

from .plugin import NativeAppError

__all__ = ["Editable", "EnvironmentFailed", "Environments", "Manifest", "OpSource", "Use", "editable_package"]

MANIFEST = "manifest.json"
MAX_USES = 200  # the most (entity, app) uses a manifest remembers


class EnvironmentFailed(NativeAppError):
    """An environment could not be resolved or installed; ``str(e)`` is uv's message."""


@dataclass(frozen=True)
class Editable:
    """A local project folder installed editable: its package name (canonical) and folder."""

    name: str
    folder: Path

    def pyproject_hash(self) -> str:
        return hashlib.sha256((self.folder / "pyproject.toml").read_bytes()).hexdigest()[:16]


def editable_package(folder: str | Path) -> Editable:
    """The editable package in ``folder``: a project with a ``pyproject.toml`` naming it.
    Raises :class:`EnvironmentFailed` saying what is wrong."""
    path = Path(folder).expanduser().resolve()
    pyproject = path / "pyproject.toml"
    if not path.is_dir():
        raise EnvironmentFailed(f"the editable package folder {path} does not exist")
    try:
        name = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"]
    except FileNotFoundError:
        raise EnvironmentFailed(f"{path} is not a Python project: it has no pyproject.toml") from None
    except (KeyError, TypeError, tomllib.TOMLDecodeError) as e:
        raise EnvironmentFailed(f"{pyproject} names no package ([project] name): {e}") from None
    return Editable(canonicalize_name(str(name)), path)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class OpSource(BaseModel):
    """A requirement operation and where it came from: an entity level of the settings
    (``level``: its id, ``org:self``, or None when the caller may not read it) or the
    app's plugin (``level`` "plugin")."""

    level: str | None
    label: str
    op: str
    requirement: str


class Use(BaseModel):
    entity_id: str
    app: str
    version: str | None = None
    at: str = Field(default_factory=_now)


class Manifest(BaseModel):
    key: str
    requirements: list[str]
    sources: list[OpSource] = Field(default_factory=list)
    python_version: str
    python_platform: str
    indexes: list[str]
    editable: dict[str, str] = Field(default_factory=dict)  # name -> folder, on this computer
    resolved: dict[str, str] = Field(default_factory=dict)  # name -> version
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)
    users: list[Use] = Field(default_factory=list)


def environment_key(
    requirements: Sequence[str], target: Target, indexes: Sequence[str], editables: Sequence[Editable] = ()
) -> str:
    data: dict[str, object] = {
        "requirements": sorted(str(Requirement(r)) for r in requirements),
        "target": [target.python_version, target.python_platform],
        "indexes": list(indexes),
    }
    if editables:  # the folders and their dependencies; the code is read at each start
        data["editable"] = sorted([e.name, str(e.folder), e.pyproject_hash()] for e in editables)
    raw = json.dumps(data, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


class Environments:
    """The environments of one org's native apps, in ``folder`` (``<key>/site``,
    ``<key>/manifest.json``). ``find_links``: local wheel folders, for tests."""

    def __init__(self, folder: Path, *, find_links: Sequence[str] = ()) -> None:
        self.folder = folder
        self.find_links = list(find_links)

    def _dir(self, key: str) -> Path:
        return self.folder / key

    def manifest(self, key: str) -> Manifest | None:
        try:
            return Manifest.model_validate_json((self._dir(key) / MANIFEST).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def site(self, key: str) -> Path:
        return self._dir(key) / "site"

    def list(self) -> list[Manifest]:
        """Every ready environment, most recently updated first."""
        out = []
        if self.folder.is_dir():
            for d in self.folder.iterdir():
                m = self.manifest(d.name) if d.is_dir() else None
                if m is not None:
                    out.append(m)
        return sorted(out, key=lambda m: m.updated_at, reverse=True)

    def ensure(
        self,
        requirements: Sequence[str],
        target: Target,
        indexes: Sequence[str],
        *,
        sources: Sequence[OpSource] = (),
        use: Use | None = None,
        editables: Sequence[Editable] = (),
    ) -> Manifest:
        """The environment for these requirements and editable packages, built when missing;
        ``use`` is recorded."""
        key = environment_key(requirements, target, indexes, editables)
        with self._lock(key):
            manifest = self.manifest(key)
            if manifest is None:
                manifest = self._build(key, requirements, target, indexes, sources, editables)
            else:
                manifest.sources = list(sources) or manifest.sources
            if use is not None:
                manifest.users = _record_use(manifest.users, use)
            self._write(key, manifest)
            return manifest

    def update(self, key: str) -> Manifest:
        """Resolve an environment's requirements again (newer releases) and reinstall it."""
        with self._lock(key):
            old = self.manifest(key)
            if old is None:
                raise KeyError(key)
            target = Target(old.python_version, old.python_platform)
            editables = [editable_package(folder) for folder in old.editable.values()]
            new = self._build(key, old.requirements, target, old.indexes, old.sources, editables)
            new.created_at, new.users = old.created_at, old.users
            self._write(key, new)
            return new

    def remove(self, key: str) -> None:
        with self._lock(key):
            shutil.rmtree(self._dir(key), ignore_errors=True)

    # -- building -------------------------------------------------------------------------

    def _lock(self, key: str) -> FileLock:
        self.folder.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.folder / f"{key}.lock"))

    def _write(self, key: str, manifest: Manifest) -> None:
        path = self._dir(key) / MANIFEST
        tmp = path.with_suffix(".tmp")
        tmp.write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def _build(
        self,
        key: str,
        requirements: Sequence[str],
        target: Target,
        indexes: Sequence[str],
        sources: Sequence[OpSource],
        editables: Sequence[Editable] = (),
    ) -> Manifest:
        folders = [e.folder for e in editables]
        try:
            pins = resolve(
                [Requirement(r) for r in requirements],
                target,
                indexes=indexes,
                find_links=self.find_links,
                editables=folders,
            )
        except ResolutionError as e:
            raise EnvironmentFailed(f"the requirements do not resolve for Python {target.python_version}:\n{e}") from e
        for e in editables:
            pins.pop(e.name, None)  # installed from its folder
        work = Path(tempfile.mkdtemp(prefix=f"{key}-", dir=self.folder))
        try:
            if pins or folders:
                self._install(pins, target, indexes, work / "site", folders)
            else:
                (work / "site").mkdir()
            manifest = Manifest(
                key=key,
                requirements=list(requirements),
                sources=list(sources),
                python_version=target.python_version,
                python_platform=target.python_platform,
                indexes=list(indexes),
                editable={e.name: str(e.folder) for e in editables},
                resolved=dict(sorted(pins.items())),
            )
            (work / MANIFEST).write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
            final = self._dir(key)
            if final.exists():
                trash = self.folder / f".old-{key}-{os.getpid()}"
                os.replace(final, trash)
                shutil.rmtree(trash, ignore_errors=True)
            os.replace(work, final)
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
        return manifest

    def _install(
        self, pins: dict[str, str], target: Target, indexes: Sequence[str], site: Path, editables: Sequence[Path] = ()
    ) -> None:
        cmd = [
            uv_executable(),
            "pip",
            "install",
            "--target",
            str(site),
            "--python-version",
            target.python_version,
            "--python-platform",
            target.python_platform,
            "--no-deps",
            "--no-config",
            "--quiet",
            *index_args(indexes),  # as resolved; no index: --no-index (never PyPI)
            *[a for fl in self.find_links for a in ("--find-links", fl)],
            *[f"{name}=={version}" for name, version in sorted(pins.items())],
            *[a for folder in editables for a in ("-e", str(folder))],  # a .pth file to the folder
        ]
        res = run_uv(cmd, cwd=site.parent)
        if res.returncode != 0:
            raise EnvironmentFailed(f"installing the packages failed:\n{(res.stderr or res.stdout).strip()}")


def _record_use(users: list[Use], use: Use) -> list[Use]:
    kept = [u for u in users if (u.entity_id, u.app) != (use.entity_id, use.app)]
    return [use, *kept][:MAX_USES]
