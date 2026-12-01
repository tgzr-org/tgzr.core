"""The launcher catalog (V3-D60): what the launchers of a ``launchers`` environment
found on this computer, as JSON the agent reads without importing them.

Written by :mod:`tgzr.dcc.core.probe`; the agent caches it per lock hash while the
executables it lists keep their modification times.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel

from .launcher import DccInstall, DccLauncher, DccProbe, Launcher, LaunchRecipe
from .registry import ProbeCache

__all__ = ["CATALOG_FORMAT", "CatalogInstall", "CatalogLauncher", "LauncherCatalog", "build_catalog"]

CATALOG_FORMAT = 1


def _mtime(path: str | Path) -> int:
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return 0


class CatalogInstall(BaseModel):
    executable: str
    mtime_ns: int = 0
    version: str | None = None  # from the install's folder name; the probe's is authoritative
    probe: DccProbe | None = None  # a DCC's Python (DccLauncher)
    launch: LaunchRecipe

    @property
    def install(self) -> DccInstall:
        return DccInstall(name="", executable=Path(self.executable), version=self.version)


class CatalogLauncher(BaseModel):
    name: str
    title: str = ""
    kind: str = "app"
    paths_env_var: str = ""
    installs: list[CatalogInstall] = []
    errors: list[str] = []  # installs that failed their probe

    def probed(self) -> list[tuple[DccInstall, DccProbe]]:
        """The probed installs, as ``choose_install`` takes them."""
        return [
            (DccInstall(name=self.name, executable=Path(i.executable), version=i.version), i.probe)
            for i in self.installs
            if i.probe is not None
        ]

    def recipe(self, executable: str | Path) -> LaunchRecipe:
        for i in self.installs:
            if Path(i.executable) == Path(executable):
                return i.launch
        raise KeyError(f"{self.name}: no install {executable}")


class LauncherCatalog(BaseModel):
    format: int = CATALOG_FORMAT
    launchers: dict[str, CatalogLauncher] = {}
    errors: list[str] = []  # launchers that failed to load

    def fresh(self) -> bool:
        """True while every listed executable keeps its modification time."""
        return all(_mtime(i.executable) == i.mtime_ns for entry in self.launchers.values() for i in entry.installs)


def build_catalog(
    found: Mapping[str, Launcher], cache: ProbeCache, *, errors: list[str] | None = None
) -> LauncherCatalog:
    """Find and probe every launcher's installs (DCC probes cached in ``cache``)."""
    catalog = LauncherCatalog(errors=list(errors or []))
    for name, launcher in sorted(found.items()):
        entry = CatalogLauncher(
            name=name,
            title=launcher.title or name.capitalize(),
            kind=launcher.kind,
            paths_env_var=launcher.paths_env_var,
        )
        try:
            installs = launcher.find_installs()
        except Exception as e:  # noqa: BLE001 - one launcher never hides the others
            entry.errors.append(f"finding installs: {type(e).__name__}: {e}")
            installs = []
        for install in installs:
            try:
                probe = cache.probe(launcher, install) if isinstance(launcher, DccLauncher) else None
                recipe = launcher.launch_recipe(install)
            except Exception as e:  # noqa: BLE001 - a broken install never hides the others
                entry.errors.append(f"{install.executable}: {type(e).__name__}: {e}")
                continue
            entry.installs.append(
                CatalogInstall(
                    executable=str(install.executable),
                    mtime_ns=_mtime(install.executable),
                    version=install.version,
                    probe=probe,
                    launch=recipe,
                )
            )
        catalog.launchers[name] = entry
    return catalog
