"""Describing a DCC (dcc.md "Describing a DCC").

A :class:`DccDescriptor` finds the installs of one DCC, probes them (runs the
DCC headless once to read its interpreter and bundled distributions) and says
how to launch one with the bootstrap. Descriptors are discovered through the
``tgzr.dcc.descriptors`` entry point group (:mod:`tgzr.dcc.core.registry`).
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
    "DccDescriptor",
    "DccInstall",
    "DccProbe",
    "ProbeFailed",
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


class DccDescriptor(ABC):
    """One DCC. ``name`` gives the profile: ``blender`` -> ``dcc:blender``."""

    name: str = ""
    title: str = ""  # "Blender", for messages
    version_expr: str = "None"  # evaluated inside the DCC by the probe
    probe_timeout: float = 180.0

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
