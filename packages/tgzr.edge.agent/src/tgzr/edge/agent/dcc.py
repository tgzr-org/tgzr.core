"""Running a ``dcc:<name>`` profile with launchers from the org (dcc.md "Launchers",
"Choosing the install", "Launching"; V3-D60).

1. build the context's ``launchers`` environment (resolved by the org, like any
   profile), run ``python -m tgzr.dcc.core.probe`` in it and read its catalog
   (cached per lock hash while the executables keep their modification times);
2. ask the org for the context with the chosen install's target and ``provided`` set;
3. pick the highest install in the spec's version range (``interpreter``),
   or refuse: "SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0";
4. after the ``--target`` build, fill the install's launch recipe with the bootstrap
   copied next to the environment (no PYTHONPATH).

The agent never imports a launcher: every command it runs comes from a recipe
written by code in a lock the org resolved.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tgzr.dcc.core.catalog import CATALOG_FORMAT, CatalogLauncher, LauncherCatalog
from tgzr.dcc.core.launcher import fill_recipe
from tgzr.dcc.core.registry import ChosenInstall, DccNotInstalled, UnknownDcc, choose_install, place_bootstrap

from .org_api import ContextAnswer
from .store import EnvInfo, Progress

if TYPE_CHECKING:
    from .agent import Agent

__all__ = [
    "LAUNCHERS_PROFILE",
    "DccChoice",
    "DccNotInstalled",
    "LauncherProbeFailed",
    "UnknownDcc",
    "catalog_for_lock",
    "choose_dcc",
    "choose_dcc_for_lock",
    "context_params",
    "dcc_name",
    "farm_dccs",
    "launcher_catalog",
]

LAUNCHERS_PROFILE = "launchers"
PROBE_TIMEOUT = 900.0  # every install of every launcher, each DCC probe up to its own timeout

# Tests give the catalog directly: (org, entity_id or None) -> catalog.
CatalogOverride = Callable[[str, "str | None"], LauncherCatalog]


class LauncherProbeFailed(RuntimeError):
    """The launcher probe did not run or its catalog could not be read."""


def _catalogs_dir(home: Path) -> Path:
    return home / "launchers"


def _latest_path(home: Path, org: str) -> Path:
    key = hashlib.sha256(org.rstrip("/").encode()).hexdigest()[:16]
    return _catalogs_dir(home) / f"latest-{key}.json"


def _read_catalog(path: Path) -> LauncherCatalog | None:
    try:
        catalog = LauncherCatalog.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return catalog if catalog.format == CATALOG_FORMAT else None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _no_launchers(detail: str) -> str:
    return (
        f"the `{LAUNCHERS_PROFILE}` environment has no launcher probe ({detail}): add a launcher package, "
        f"e.g. tgzr.dcc.blender, to the org's `{LAUNCHERS_PROFILE}` environment profile"
    )


def run_probe(home: Path, info: EnvInfo, *, timeout: float = PROBE_TIMEOUT) -> LauncherCatalog:
    """Run the launcher probe in a ``launchers`` venv and read its catalog."""
    if info.python is None:
        raise LauncherProbeFailed(f"the {LAUNCHERS_PROFILE} environment {info.lock_hash[:12]} has no Python")
    out = _catalogs_dir(home) / f"{info.lock_hash}.probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["VIRTUAL_ENV"] = str(info.env_path)
    env["PATH"] = str(info.python.parent) + os.pathsep + env.get("PATH", "")
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    argv = [str(info.python), "-m", "tgzr.dcc.core.probe", "--home", str(home), "--out", str(out)]
    try:
        proc = subprocess.run(
            argv,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LauncherProbeFailed(f"the launcher probe did not run: {e}") from e
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        if "No module named" in output and "tgzr.dcc" in output:
            raise UnknownDcc(_no_launchers(output.splitlines()[-1]))
        tail = "\n".join(output.splitlines()[-10:])
        raise LauncherProbeFailed(f"the launcher probe failed (exit code {proc.returncode}):\n{tail}")
    try:
        data: Any = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise LauncherProbeFailed(f"the launcher probe wrote no catalog: {e}") from e
    finally:
        out.unlink(missing_ok=True)
    fmt = data.get("format") if isinstance(data, dict) else None
    if fmt != CATALOG_FORMAT:
        raise LauncherProbeFailed(
            f"the launcher catalog has format {fmt!r}; this agent reads format {CATALOG_FORMAT} "
            "(the launchers environment and the agent need matching tgzr.dcc.core versions)"
        )
    return LauncherCatalog.model_validate(data)


def catalog_for_env(home: Path, org: str, info: EnvInfo, *, refresh: bool = False) -> LauncherCatalog:
    """The catalog of a ``launchers`` environment: cached per lock hash while fresh."""
    path = _catalogs_dir(home) / f"{info.lock_hash}.json"
    catalog = None if refresh else _read_catalog(path)
    if catalog is None or not catalog.fresh():
        catalog = run_probe(home, info)
        text = catalog.model_dump_json(indent=1)
        _write(path, text)
        _write(_latest_path(home, org), text)  # a farm node chooses from it (no queries with a job token)
    return catalog


def launcher_catalog(
    agent: Agent,
    org: str,
    entity_id: str,
    *,
    refresh: bool = False,
    progress: Progress = lambda _m: None,
) -> LauncherCatalog:
    """The launchers of ``entity_id``'s context (its ``launchers`` profile)."""
    override: CatalogOverride | None = agent.launcher_catalog_override
    if override is not None:
        return override(org, entity_id)
    progress("finding the launchers")
    _answer, info, _note = agent.ensure_context(org, entity_id, LAUNCHERS_PROFILE, progress=progress)
    return catalog_for_env(agent.home, org, info, refresh=refresh)


def catalog_for_lock(
    agent: Agent,
    org: str,
    lock_hash: str,
    lock_text: str | None = None,
    *,
    refresh: bool = False,
    progress: Progress = lambda _m: None,
) -> LauncherCatalog:
    """The catalog of a ``launchers`` lock given by hash (a farm host, V3-D57)."""
    override: CatalogOverride | None = agent.launcher_catalog_override
    if override is not None:
        return override(org, None)
    info = agent.ensure(org, lock_hash, kind="venv", lock_text=lock_text, what=LAUNCHERS_PROFILE, progress=progress)
    return catalog_for_env(agent.home, org, info, refresh=refresh)


def latest_catalog(agent: Agent, org: str) -> LauncherCatalog | None:
    override: CatalogOverride | None = agent.launcher_catalog_override
    if override is not None:
        return override(org, None)
    return _read_catalog(_latest_path(agent.home, org))


def farm_dccs(catalog: LauncherCatalog) -> list[dict[str, Any]]:
    """Every DCC install of the catalog, as a host reports them to the org
    (V3-D57, ``POST /hosts/me/dccs``): name, version, Python target, bundled packages."""
    out: list[dict[str, Any]] = []
    for name, entry in sorted(catalog.launchers.items()):
        if entry.kind != "dcc":
            continue
        for _install, probe in entry.probed():
            out.append(
                {
                    "name": name,
                    "version": probe.dcc_version,
                    "python_version": probe.python_minor,
                    "python_platform": probe.python_platform,
                    "provided": dict(probe.provided),
                }
            )
    return out


def dcc_name(profile: str, dcc: Any) -> str | None:
    """The DCC to launch through its launcher, or None. A ``dcc`` mapping
    giving ``python`` (an interpreter path) is a bare embedded interpreter, run as is."""
    if isinstance(dcc, Mapping):
        if dcc.get("python"):  # pyright: ignore[reportUnknownMemberType]
            return None
        name = dcc.get("name")  # pyright: ignore[reportUnknownMemberType]
        if name:
            return str(name)  # pyright: ignore[reportUnknownArgumentType]
    elif isinstance(dcc, str) and dcc:
        return dcc
    if profile.startswith("dcc:") and len(profile) > 4:
        return profile[4:]
    return None


def context_params(dcc: Mapping[str, Any], target: dict[str, str]) -> dict[str, Any]:
    """Fill ``target`` from a DCC mapping and return the query's extra params."""
    extra: dict[str, Any] = {}
    if dcc.get("python_version"):
        target["python_version"] = str(dcc["python_version"])
    if dcc.get("python_platform"):
        target["python_platform"] = str(dcc["python_platform"])
    if dcc.get("version"):
        extra["dcc_version"] = str(dcc["version"])
    if dcc.get("provided"):
        extra["provided"] = dict(dcc["provided"])
    return extra


def _target_of(c: ChosenInstall) -> tuple[str, str, dict[str, str]]:
    return c.probe.python_minor, c.probe.python_platform, c.probe.provided


def _entry(catalog: LauncherCatalog, name: str, what: str) -> CatalogLauncher:
    entry = catalog.launchers.get(name)
    if entry is None or entry.kind != "dcc":
        known = ", ".join(sorted(n for n, e in catalog.launchers.items() if e.kind == "dcc")) or "none"
        errors = "".join(f"\n  {e}" for e in catalog.errors)
        raise UnknownDcc(
            f"{what} needs {name.capitalize()}: no launcher for {name!r} in its `{LAUNCHERS_PROFILE}` environment "
            f"(known DCCs: {known}); add tgzr.dcc.{name} to the org's `{LAUNCHERS_PROFILE}` environment profile"
            + errors
        )
    return entry


def _not_found(what: str, entry: CatalogLauncher, wanted: str = "") -> DccNotInstalled:
    errors = "".join(f"\n  {e}" for e in entry.errors)
    return DccNotInstalled(
        f"{what} needs {entry.title}{wanted}, which was not found on this computer "
        f"(install it, or list its executable in {entry.paths_env_var})" + errors
    )


@dataclass
class DccChoice:
    launcher: CatalogLauncher
    chosen: ChosenInstall
    answer: tuple[ContextAnswer, str] | None = None  # the context answer for this install, when already asked

    @property
    def mapping(self) -> dict[str, Any]:
        return self.chosen.as_run_dcc()

    def launch(self, info: EnvInfo, files: list[Path], *, background: bool = False) -> tuple[list[str], dict[str, str]]:
        recipe = self.launcher.recipe(self.chosen.install.executable)
        if background and recipe.background_argv is None:
            raise ValueError(f"{self.launcher.title} has no background mode")
        bootstrap = place_bootstrap(info.path)
        return fill_recipe(recipe, bootstrap=bootstrap, site=info.env_path, files=files, background=background)


def choose_dcc(
    agent: Agent,
    org: str,
    entity_id: str,
    profile: str,
    name: str,
    *,
    progress: Progress = lambda _m: None,
) -> DccChoice:
    from .agent import host_target

    catalog = launcher_catalog(agent, org, entity_id, progress=progress)
    entry = _entry(catalog, name, entity_id)
    if not entry.probed() and agent.launcher_catalog_override is None:
        # The catalog may predate an install: probe again before refusing.
        catalog = launcher_catalog(agent, org, entity_id, refresh=True, progress=progress)
        entry = _entry(catalog, name, entity_id)
    probed = entry.probed()
    if not probed:
        raise _not_found(entity_id, entry)
    progress(f"choosing {entry.title}")
    highest = choose_install(probed, "", what=entity_id, title=entry.title)
    target = host_target()
    extra = context_params(highest.as_run_dcc(), target)
    answer = agent.context(org, entity_id, profile, target=target, extra=extra)
    chosen = choose_install(probed, answer[0].interpreter, what=entity_id, title=entry.title)
    if chosen.install != highest.install and _target_of(chosen) != _target_of(highest):
        answer = None  # ensure_context asks again with this install's target
    return DccChoice(entry, chosen, answer)


def choose_dcc_for_lock(
    agent: Agent,
    org: str,
    name: str,
    lock_text: str,
    *,
    what: str = "This job",
    progress: Progress = lambda _m: None,
) -> DccChoice:
    """A farm job's DCC (V3-D33: its token runs no queries): the highest install
    whose Python matches the lock's ``# target:`` header, from this node's latest
    launcher catalog (written by ``tgzr reactors report-dccs``), without asking the org."""
    from tgzr.dcc.core.bootstrap import _platform_matches  # pyright: ignore[reportPrivateUsage]

    from .agent import lock_target

    catalog = latest_catalog(agent, org)
    if catalog is None:
        raise DccNotInstalled(
            f"{what} needs {name.capitalize()}: this node has no launcher catalog for {org}; "
            f"run 'tgzr reactors report-dccs --org {org}' on it"
        )
    entry = _entry(catalog, name, what)
    progress(f"choosing {entry.title}")
    target = lock_target(lock_text)
    probed = [
        (i, p)
        for i, p in entry.probed()
        if target is None or (p.python_minor == target[0] and _platform_matches(target[1], p.python_platform))
    ]
    if not probed:
        wanted = f" with Python {target[0]} on {target[1]}" if target else ""
        raise _not_found(what, entry, wanted)
    return DccChoice(entry, choose_install(probed, "", what=what, title=entry.title))
