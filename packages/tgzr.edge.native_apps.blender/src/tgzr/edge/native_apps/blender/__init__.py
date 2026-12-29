"""Blender for Native Apps (V3-D61): a native app plugin (``tgzr.libs.native_apps``).

- **Versions:** the Blender versions it supports, each with the Python it bundles.
- **Installs:** found in the standard places of each system (``find_installs``); an install
  anywhere else (a portable Blender) is set in Native Apps: its executable or its folder.
- **Inside Blender:** with an environment (packages from the settings, editable packages),
  Blender starts with this package's ``startup.py`` (``--python``, the installed file), which
  puts the environment first on ``sys.path`` and calls the startup hooks the environment's
  packages declare (entry point group ``tgzr.native_apps.blender.startup``). Without one,
  Blender starts as is. Code inside Blender gets the org with ``tgzr.orgs.connect.script.current``,
  and the services of the environment's packages (``TGZR_SERVICES=1``: ``current.service(...)``).
"""

from __future__ import annotations

import glob
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from tgzr.libs.native_apps import Install, LaunchRequest, LaunchSpec, NativeApp
from tgzr.orgs.contract.cascading import EnvVarOps

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["STARTUP", "STARTUP_GROUP", "Blender", "install_version"]

STARTUP = Path(__file__).with_name("startup.py")  # run by Blender, never imported
STARTUP_GROUP = "tgzr.native_apps.blender.startup"
SERVICES_VAR = "TGZR_SERVICES"  # read by tgzr.orgs.connect.script
_VERSION_DIR = re.compile(r"^\d+\.\d+$")


def _patterns() -> list[str]:
    """Where Blender is installed by default, per system (globs)."""
    if sys.platform == "win32":  # pragma: no cover - checked on Windows
        program_files = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)")]
        out = [os.path.join(p, "Blender Foundation", "Blender*", "blender.exe") for p in program_files if p]
        out += [os.path.join(p, "Steam", "steamapps", "common", "Blender", "blender.exe") for p in program_files if p]
        return out
    if sys.platform == "darwin":  # pragma: no cover - checked on macOS
        return [
            "/Applications/Blender*.app/Contents/MacOS/Blender",
            os.path.expanduser("~/Applications/Blender*.app/Contents/MacOS/Blender"),
        ]
    return ["/snap/blender/current/blender", "/opt/blender*/blender", os.path.expanduser("~/blender*/blender")]


def install_version(executable: Path) -> str | None:
    """The version of the Blender at ``executable``: the ``X.Y`` folder Blender keeps next to
    its executable (``Resources/X.Y`` on macOS); None when there is none."""
    folders = [executable.parent, executable.parent.parent / "Resources"]
    for folder in folders:
        try:
            names = [p.name for p in folder.iterdir() if p.is_dir() and _VERSION_DIR.match(p.name)]
        except OSError:
            continue
        if names:
            return max(names, key=lambda n: tuple(int(x) for x in n.split(".")))
    return None


class Blender(NativeApp):
    name = "blender"
    title = "Blender"
    extensions = (".blend",)
    # The Python each Blender version bundles (Blender's release notes; 5.3 checked on its install).
    versions: Mapping[str, str | None] = {"4.2": "3.11", "4.5": "3.11", "5.3": "3.13"}
    finds_installs = True
    runs_entries = True  # startup.py calls TGZR_NATIVE_APP_ENTRY

    def find_installs(self) -> list[Install]:
        seen: set[Path] = set()
        out: list[Install] = []
        for pattern in _patterns():
            for match in sorted(glob.glob(pattern)):
                exe = Path(match)
                key = exe.resolve()
                if key in seen or not exe.is_file():
                    continue
                seen.add(key)
                out.append(Install(install_version(exe), exe))
        return out

    def executable_of(self, configured: Path) -> Path:
        """An executable, or a Blender folder (``blender.exe``, ``blender`` or a macOS ``.app``)."""
        if configured.is_dir():
            for name in ("blender.exe", "blender", "Contents/MacOS/Blender"):
                if (configured / name).is_file():
                    return configured / name
        return configured

    def launch(self, request: LaunchRequest) -> LaunchSpec:
        argv = [str(request.executable)]
        if request.background:
            argv.append("-b")
        argv += list(request.files[:1])  # Blender opens one file, before the startup script runs
        if request.background:  # before --python: it applies to the scripts after it
            argv += ["--python-exit-code", "1"]
        env = EnvVarOps()
        if request.site is not None:  # an environment: its startup hooks, then the entry, run
            argv += ["--python", str(STARTUP)]
            env = EnvVarOps.of(("set", SERVICES_VAR, "1"))  # its service packages load; the settings may say no
        return LaunchSpec(argv=argv, env=env)
