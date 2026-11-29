"""Running a ``dcc:<name>`` profile (dcc.md "Choosing the install", "Launching").

1. find the DCC's installs and probe them (cached in ``<home>/dcc/<name>/``);
2. ask the org for the context with the probe's target and ``provided`` set;
3. pick the highest install in the spec's version range (``interpreter``),
   or refuse: "SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0";
4. after the ``--target`` build, launch the DCC's executable with the bootstrap
   copied next to the environment (no PYTHONPATH).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tgzr.dcc.core.descriptor import DccDescriptor
from tgzr.dcc.core.registry import (
    ChosenInstall,
    DccNotInstalled,
    ProbeCache,
    UnknownDcc,
    choose_install,
    descriptors,
    place_bootstrap,
    probe_all,
)

from .org_api import ContextAnswer
from .store import EnvInfo, Progress

if TYPE_CHECKING:
    from .agent import Agent

__all__ = ["DccChoice", "DccNotInstalled", "UnknownDcc", "choose_dcc", "context_params", "dcc_name", "farm_dccs"]


def farm_dccs(home: Path, found: Mapping[str, DccDescriptor] | None = None) -> list[dict[str, Any]]:
    """Every DCC install of this machine, probed (cached), as a host reports them to the org
    (V3-D57, ``POST /hosts/me/dccs``): name, version, Python target, bundled packages."""
    found = found if found is not None else descriptors()
    out: list[dict[str, Any]] = []
    for name, desc in sorted(found.items()):
        for _install, probe in probe_all(ProbeCache(home), desc):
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
    """The DCC to launch through its descriptor, or None. A ``dcc`` mapping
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


@dataclass
class DccChoice:
    descriptor: DccDescriptor
    chosen: ChosenInstall
    answer: tuple[ContextAnswer, str] | None = None  # the context answer for this install, when already asked

    @property
    def mapping(self) -> dict[str, Any]:
        return self.chosen.as_run_dcc()

    def launch(self, info: EnvInfo, files: list[Path], *, background: bool = False) -> tuple[list[str], dict[str, str]]:
        bootstrap = place_bootstrap(info.path)
        argv = self.descriptor.launch_argv(self.chosen.install, bootstrap, files, background=background)
        return argv, self.descriptor.launch_env(self.chosen.install, info.env_path)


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

    found = agent.dcc_descriptors if agent.dcc_descriptors is not None else descriptors()
    if name not in found:
        known = ", ".join(sorted(found)) or "none"
        raise UnknownDcc(f"no tgzr integration for {name!r} is installed with the agent (known DCCs: {known})")
    desc = found[name]
    title = desc.title or name.capitalize()
    progress(f"looking for {title}")
    probed = probe_all(ProbeCache(agent.home), desc)
    if not probed:
        raise DccNotInstalled(
            f"{entity_id} needs {title}, which was not found on this computer "
            f"(install it, or list its executable in {desc.paths_env_var})"
        )
    highest = choose_install(probed, "", what=entity_id, title=title)
    target = host_target()
    extra = context_params(highest.as_run_dcc(), target)
    answer = agent.context(org, entity_id, profile, target=target, extra=extra)
    chosen = choose_install(probed, answer[0].interpreter, what=entity_id, title=title)
    if chosen.install != highest.install and _target_of(chosen) != _target_of(highest):
        answer = None  # ensure_context asks again with this install's target
    return DccChoice(desc, chosen, answer)


def choose_dcc_for_lock(
    agent: Agent,
    name: str,
    lock_text: str,
    *,
    what: str = "This job",
    progress: Progress = lambda _m: None,
) -> DccChoice:
    """A farm job's DCC (V3-D33: its token runs no queries): the highest install
    whose Python matches the lock's ``# target:`` header, without asking the org."""
    from tgzr.dcc.core.bootstrap import _platform_matches  # pyright: ignore[reportPrivateUsage]

    from .agent import lock_target

    found = agent.dcc_descriptors if agent.dcc_descriptors is not None else descriptors()
    if name not in found:
        known = ", ".join(sorted(found)) or "none"
        raise UnknownDcc(f"no tgzr integration for {name!r} is installed with the agent (known DCCs: {known})")
    desc = found[name]
    title = desc.title or name.capitalize()
    progress(f"looking for {title}")
    target = lock_target(lock_text)
    probed = [
        (i, p)
        for i, p in probe_all(ProbeCache(agent.home), desc)
        if target is None or (p.python_minor == target[0] and _platform_matches(target[1], p.python_platform))
    ]
    if not probed:
        wanted = f" with Python {target[0]} on {target[1]}" if target else ""
        raise DccNotInstalled(f"{what} needs {title}{wanted}, which was not found on this computer")
    return DccChoice(desc, choose_install(probed, "", what=what, title=title))
