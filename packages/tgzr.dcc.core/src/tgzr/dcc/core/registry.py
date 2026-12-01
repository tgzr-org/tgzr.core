"""Loading launchers, caching probes, choosing the install for a version range,
and placing the bootstrap (dcc.md "Launchers", "Choosing the install", "Launching").

``launchers()`` runs in the ``launchers`` environment (the probe, V3-D60); the agent
uses the rest with the probe's catalog.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from .launcher import DccInstall, DccLauncher, DccProbe, Launcher

__all__ = [
    "LAUNCHERS_GROUP",
    "ChosenInstall",
    "DccNotInstalled",
    "ProbeCache",
    "UnknownDcc",
    "choose_install",
    "launchers",
    "place_bootstrap",
    "probe_all",
]

LAUNCHERS_GROUP = "tgzr.launchers"


class UnknownDcc(LookupError):
    pass


class DccNotInstalled(LookupError):
    """No install of the DCC matches the entity's version range."""


def launchers() -> tuple[dict[str, Launcher], list[str]]:
    """The launchers of this environment, by name (``tgzr.launchers`` entry points),
    and the errors of those that failed to load (they never hide the others)."""
    found: dict[str, Launcher] = {}
    errors: list[str] = []
    for ep in entry_points(group=LAUNCHERS_GROUP):
        try:
            obj = ep.load()
            inst = obj() if isinstance(obj, type) else obj
        except Exception as e:  # noqa: BLE001 - reported in the catalog
            errors.append(f"{ep.name} ({ep.value}): {type(e).__name__}: {e}")
            continue
        if isinstance(inst, Launcher):
            found[inst.name or ep.name] = inst
        else:
            errors.append(f"{ep.name} ({ep.value}): not a Launcher")
    return found, errors


class ProbeCache:
    """Probes cached per executable path and modification time, in
    ``<home>/dcc/<name>/<hash>.json``."""

    def __init__(self, home: Path) -> None:
        self.root = home / "dcc"

    def path(self, install: DccInstall) -> Path:
        exe = Path(install.executable)
        mtime = exe.stat().st_mtime_ns if exe.exists() else 0
        key = hashlib.sha256(f"{exe.resolve()}|{mtime}".encode()).hexdigest()[:24]
        return self.root / install.name / f"{key}.json"

    def probe(self, desc: DccLauncher, install: DccInstall) -> DccProbe:
        path = self.path(install)
        if path.is_file():
            try:
                return DccProbe.model_validate_json(path.read_text(encoding="utf-8"))
            except ValueError:
                pass  # a broken cache file: probe again
        result = desc.probe(install)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({**result.model_dump(), "executable": str(install.executable)}, indent=1), encoding="utf-8"
        )
        os.replace(tmp, path)
        return result


@dataclass(frozen=True)
class ChosenInstall:
    install: DccInstall
    probe: DccProbe

    def as_run_dcc(self) -> dict[str, object]:
        """The ``dcc`` mapping the agent's environment code takes."""
        return {
            "name": self.install.name,
            "executable": str(self.install.executable),
            "python": self.probe.python_executable,
            "python_version": self.probe.python_minor,
            "python_platform": self.probe.python_platform,
            "version": self.probe.dcc_version,
            "provided": dict(self.probe.provided),
        }


def _version(v: str) -> Version | None:
    try:
        return Version(v)
    except InvalidVersion:
        return None


def _as_range(text: str) -> str:
    """A bare version is a range too: ``5.3`` -> ``==5.3.*``, ``5.3.1`` -> ``==5.3.1``."""
    text = text.strip()
    if text and text[0].isdigit():
        return f"=={text}.*" if text.count(".") < 2 and "*" not in text else f"=={text}"
    return text


def choose_install(
    probed: Iterable[tuple[DccInstall, DccProbe]],
    version_range: str = "",
    *,
    what: str = "This context",
    title: str = "",
) -> ChosenInstall:
    """The highest installed version in ``version_range`` (any when empty).
    Refuses with "SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0"."""
    rows = [(i, p, _version(p.dcc_version)) for i, p in probed]
    rows = [r for r in rows if r[2] is not None]
    rows.sort(key=lambda r: r[2] or Version("0"), reverse=True)
    label = title or (rows[0][0].name.capitalize() if rows else "the DCC")
    try:
        spec = SpecifierSet(_as_range(version_range))
    except InvalidSpecifier as e:
        raise DccNotInstalled(f"{what}: {version_range!r} is not a version range ({e})") from e
    for install, probe, version in rows:
        if version is not None and spec.contains(version, prereleases=True):
            return ChosenInstall(install, probe)
    installed = ", ".join(sorted({p.dcc_version for _i, p, _v in rows}, key=lambda v: _version(v) or Version("0")))
    rng = f" {version_range.strip()}" if version_range.strip() else ""
    raise DccNotInstalled(f"{what} needs {label}{rng}; installed: {installed or 'none'}")


def bootstrap_source() -> Path:
    return Path(__file__).with_name("bootstrap.py")


def place_bootstrap(env_folder: Path) -> Path:
    """Copy the bootstrap next to the environment (not into it): ``<env>/tgzr_bootstrap.py``.
    The copy is refreshed when the agent's own bootstrap changed."""
    dest = env_folder / "tgzr_bootstrap.py"
    src = bootstrap_source()
    if not dest.is_file() or dest.read_bytes() != src.read_bytes():
        tmp = dest.with_suffix(".tmp")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    return dest


def probe_all(cache: ProbeCache, desc: DccLauncher) -> list[tuple[DccInstall, DccProbe]]:
    """Probe every install (cached); installs that fail the probe are left out."""
    out: list[tuple[DccInstall, DccProbe]] = []
    for install in desc.find_installs():
        try:
            out.append((install, cache.probe(desc, install)))
        except Exception:  # noqa: BLE001 - a broken install must not hide the others
            continue
    return out
