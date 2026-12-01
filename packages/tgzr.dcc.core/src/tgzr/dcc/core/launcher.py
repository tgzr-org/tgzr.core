"""Launchers (V3-D60, dcc.md "Launchers").

A :class:`Launcher` finds the installs of one launchable thing, probes them and
says how to start one, as a :class:`LaunchRecipe` (data the agent fills). A
:class:`DccLauncher` launches a DCC: its probe runs the DCC headless once to read
its interpreter and bundled distributions, and its command runs the bootstrap.

Launchers are entry points of the ``tgzr.launchers`` group. The agent never
imports them: it runs :mod:`tgzr.dcc.core.probe` in the ``launchers`` environment
the org resolves and reads its JSON (:mod:`tgzr.dcc.core.catalog`).
"""

from __future__ import annotations

import json
import os
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path

from pydantic import BaseModel, ConfigDict

__all__ = [
    "PROBE_MARKER",
    "PROBE_SCRIPT",
    "DccInstall",
    "DccLauncher",
    "DccProbe",
    "LaunchRecipe",
    "Launcher",
    "ProbeFailed",
    "fill_recipe",
    "parse_probe_output",
    "probe_script",
]

PROBE_MARKER = "TGZR_DCC_PROBE:"

# Run by the DCC's own interpreter: stdlib only, one line of JSON after the marker.
PROBE_SCRIPT = """
import importlib.metadata as _m, json as _j, platform as _p, sys as _s
_d = {}
for _x in _m.distributions():
    try:
        _n = _x.metadata["Name"]
    except Exception:
        _n = None
    if _n and _n not in _d:
        _d[_n] = _x.version
_mach = _p.machine().lower()
_arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(_mach, _mach)
if _s.platform == "win32":
    _plat = _arch + "-pc-windows-msvc"
elif _s.platform == "darwin":
    _plat = _arch + "-apple-darwin"
else:
    _plat = _arch + "-unknown-linux-gnu"
try:
    _v = eval(__TGZR_VERSION_EXPR__)
except Exception:
    _v = None
print("%s" + _j.dumps({"dcc_version": _v, "python_version": "%d.%d.%d" % _s.version_info[:3],
    "python_platform": _plat, "python_executable": _s.executable, "provided": _d}), flush=True)
""".replace("%s", PROBE_MARKER, 1)


def probe_script(version_expr: str = "None") -> str:
    """The probe, with the DCC's own expression for its version (``bpy.app.version_string``...)."""
    return PROBE_SCRIPT.replace("__TGZR_VERSION_EXPR__", repr(version_expr))


class ProbeFailed(Exception):
    """The DCC did not run the probe or its answer could not be read."""


class DccInstall(BaseModel):
    """One install of a DCC: its executable and, when the folder says it, its version."""

    model_config = ConfigDict(frozen=True)

    name: str
    executable: Path
    version: str | None = None  # from the install's folder name; the probe's is authoritative


class DccProbe(BaseModel):
    """What the DCC's embedded Python is (dcc.md)."""

    dcc_version: str
    python_version: str  # "3.13.9"
    python_platform: str  # a uv target triple
    python_executable: str = ""  # the interpreter uv builds the --target folder with
    provided: dict[str, str] = {}  # distributions bundled with the DCC: name -> version

    @property
    def python_minor(self) -> str:
        return ".".join(self.python_version.split(".")[:2])


def parse_probe_output(output: str, *, dcc_version: str | None = None) -> DccProbe:
    """The probe's JSON line from the DCC's output (DCCs print a lot around it)."""
    for line in output.splitlines():
        if line.startswith(PROBE_MARKER):
            data = json.loads(line[len(PROBE_MARKER) :])
            if not data.get("dcc_version"):
                data["dcc_version"] = dcc_version or "unknown"
            return DccProbe.model_validate(data)
    tail = "\n".join(output.strip().splitlines()[-10:])
    raise ProbeFailed(f"the probe printed no result. Last lines:\n{tail}")


class LaunchRecipe(BaseModel):
    """How to start one install, as data: the agent only fills the placeholders.

    In ``argv``, ``background_argv`` and ``env`` values: ``{bootstrap}`` (the bootstrap
    copied next to the environment), ``{site}`` (the package folder), ``{files}`` (an
    item replaced by every file, in order), ``{file}`` (the first file; an item holding
    it is dropped when there is none). ``background_argv`` is the command without a
    window (None: the launcher has no background mode)."""

    model_config = ConfigDict(frozen=True)

    argv: list[str]
    background_argv: list[str] | None = None
    env: dict[str, str] = {}


def _fill(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def fill_recipe(
    recipe: LaunchRecipe, *, bootstrap: Path, site: Path, files: list[Path], background: bool = False
) -> tuple[list[str], dict[str, str]]:
    """The command and the variables to start the install."""
    template = recipe.background_argv if background else recipe.argv
    if template is None:
        raise ValueError("this launcher has no background mode")
    values = {"bootstrap": str(bootstrap), "site": str(site)}
    argv: list[str] = []
    for item in template:
        if item == "{files}":
            argv.extend(str(f) for f in files)
        elif "{file}" in item:
            if files:
                argv.append(_fill(item, {**values, "file": str(files[0])}))
        else:
            argv.append(_fill(item, values))
    env = {k: _fill(v, {**values, "file": str(files[0]) if files else ""}) for k, v in recipe.env.items()}
    return argv, env


class Launcher(ABC):
    """One launchable thing (a DCC, a tool...). ``name`` identifies it: for a DCC,
    ``blender`` gives the session profile ``dcc:blender``."""

    name: str = ""
    title: str = ""  # "Blender", for messages
    kind: str = "app"  # "dcc" for a DccLauncher

    @property
    def paths_env_var(self) -> str:
        return f"TGZR_DCC_{self.name.upper()}_PATHS"

    def env_paths(self) -> list[Path]:
        """``TGZR_DCC_<NAME>_PATHS``: executables or folders holding one, ``os.pathsep`` separated."""
        raw = os.environ.get(self.paths_env_var, "")
        return [Path(p) for p in raw.split(os.pathsep) if p.strip()]

    @abstractmethod
    def find_installs(self) -> list[DccInstall]:
        """Known locations per OS, plus ``TGZR_DCC_<NAME>_PATHS``."""

    def probe(self, install: DccInstall) -> BaseModel | None:
        """What the install is (a DCC: its Python); None when nothing needs probing."""
        return None

    @abstractmethod
    def launch_recipe(self, install: DccInstall) -> LaunchRecipe:
        """How to start ``install``."""


# Sentinels: launch_argv / launch_env are called with them and the recipe keeps placeholders.
_BOOT = "__tgzr_bootstrap__"
_SITE = "__tgzr_site__"
_FILES = ("__tgzr_file_0__", "__tgzr_file_1__")


def _template(argv: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(argv):
        item = argv[i]
        if item == _FILES[0] and i + 1 < len(argv) and argv[i + 1] == _FILES[1]:
            out.append("{files}")
            i += 2
            continue
        if _FILES[1] in item:
            raise ValueError("a launcher passing the second file alone: override launch_recipe")
        out.append(item.replace(_BOOT, "{bootstrap}").replace(_SITE, "{site}").replace(_FILES[0], "{file}"))
        i += 1
    return out


class DccLauncher(Launcher):
    """A DCC: ``launch_argv`` / ``launch_env`` give its command with the bootstrap;
    ``launch_recipe`` turns them into data (override it for a command they cannot
    express)."""

    kind = "dcc"
    version_expr: str = "None"  # evaluated inside the DCC by the probe
    probe_timeout: float = 180.0
    has_background: bool = True

    @abstractmethod
    def probe_argv(self, install: DccInstall, script: str) -> list[str]:
        """The command running ``script`` with the DCC's Python, headless."""

    def probe(self, install: DccInstall) -> DccProbe:
        """Run the DCC's Python once and read the result (uncached: see ``ProbeCache``)."""
        argv = self.probe_argv(install, probe_script(self.version_expr))
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.probe_timeout,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProbeFailed(f"{install.executable} could not run the probe: {e}") from e
        return parse_probe_output(proc.stdout + "\n" + proc.stderr, dcc_version=install.version)

    @abstractmethod
    def launch_argv(
        self, install: DccInstall, bootstrap: Path, files: list[Path], *, background: bool = False
    ) -> list[str]:
        """The command starting the DCC so that it runs ``bootstrap`` after startup;
        ``background``: without its window (``blender -b``, ``mayapy``, ``hython``,
        ``nuke -t``; V3-D52)."""

    def launch_env(self, install: DccInstall, site: Path) -> dict[str, str]:
        """Variables the DCC needs on top of the context variables. The bootstrap
        finds the package folder through ``TGZR_DCC_SITE``; nothing goes on PYTHONPATH."""
        return {"TGZR_DCC_SITE": str(site), "TGZR_DCC_NAME": self.name}

    def launch_recipe(self, install: DccInstall) -> LaunchRecipe:
        files = [Path(f) for f in _FILES]
        argv = _template(self.launch_argv(install, Path(_BOOT), files))
        background = (
            _template(self.launch_argv(install, Path(_BOOT), files, background=True)) if self.has_background else None
        )
        env = {
            k: v.replace(_SITE, "{site}").replace(_BOOT, "{bootstrap}")
            for k, v in self.launch_env(install, Path(_SITE)).items()
        }
        return LaunchRecipe(argv=argv, background_argv=background, env=env)
