"""Finding, probing and launching Blender (dcc.md "Blender", V3-D60). No ``bpy`` here:
the launcher probe imports this module in the ``launchers`` environment."""

from __future__ import annotations

import glob
import os
import re
import sys
from pathlib import Path

from tgzr.dcc.core.launcher import DccInstall, DccLauncher

__all__ = ["BlenderLauncher"]

_VERSION_IN_NAME = re.compile(r"(\d+\.\d+(?:\.\d+)?)")


def _exe_name() -> str:
    return "blender.exe" if sys.platform == "win32" else "blender"


def _standard_patterns() -> list[str]:
    home = str(Path.home())
    if sys.platform == "win32":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        return [
            os.path.join(pf, "Blender Foundation", "Blender*", "blender.exe"),
            os.path.join(pf86, "Steam", "steamapps", "common", "Blender", "blender.exe"),
            os.path.join(pf, "WindowsApps", "BlenderFoundation.Blender*", "Blender", "blender.exe"),
        ]
    if sys.platform == "darwin":
        return [
            "/Applications/Blender*.app/Contents/MacOS/Blender",
            os.path.join(home, "Applications", "Blender*.app", "Contents", "MacOS", "Blender"),
            os.path.join(
                home, "Library/Application Support/Steam/steamapps/common/Blender/Blender.app/Contents/MacOS/Blender"
            ),
        ]
    return [
        "/usr/bin/blender",
        "/usr/local/bin/blender",
        "/snap/bin/blender",
        "/opt/blender*/blender",
        os.path.join(home, "blender*", "blender"),
        os.path.join(home, ".steam", "steam", "steamapps", "common", "Blender", "blender"),
        os.path.join(home, ".local", "share", "Steam", "steamapps", "common", "Blender", "blender"),
    ]


def _version_from_path(exe: Path) -> str | None:
    for part in (exe.parent.name, exe.parent.parent.name):
        m = _VERSION_IN_NAME.search(part)
        if m:
            return m.group(1)
    return None


class BlenderLauncher(DccLauncher):
    name = "blender"
    title = "Blender"
    version_expr = "__import__('bpy').app.version_string.split()[0]"

    def __init__(self, patterns: list[str] | None = None) -> None:
        self._patterns = patterns

    def find_installs(self) -> list[DccInstall]:
        candidates: list[Path] = []
        for p in self.env_paths():
            candidates.append(p / _exe_name() if p.is_dir() else p)
        for pattern in self._patterns if self._patterns is not None else _standard_patterns():
            try:
                candidates.extend(Path(m) for m in sorted(glob.glob(pattern)))
            except OSError:  # WindowsApps is often unreadable
                continue
        seen: set[str] = set()
        installs: list[DccInstall] = []
        for exe in candidates:
            try:
                if not exe.is_file():
                    continue
                key = os.path.normcase(str(exe.resolve()))
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            installs.append(DccInstall(name=self.name, executable=exe, version=_version_from_path(exe)))
        return installs

    def probe_argv(self, install: DccInstall, script: str) -> list[str]:
        return [str(install.executable), "-b", "--factory-startup", "--python-expr", script]

    def launch_argv(
        self, install: DccInstall, bootstrap: Path, files: list[Path], *, background: bool = False
    ) -> list[str]:
        """``blender [-b] [file] --python <bootstrap>``: Blender opens the file first,
        then runs the bootstrap, which checks the open file's context."""
        argv = [str(install.executable)]
        if background:
            argv.append("-b")
        argv += [str(f) for f in files[:1]]  # Blender opens one file
        argv += ["--python", str(bootstrap)]
        return argv
