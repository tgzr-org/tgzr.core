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

__all__ = ["DccChoice", "DccNotInstalled", "UnknownDcc", "choose_dcc", "context_params", "dcc_name"]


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
