"""Registering the ``tgzr://`` scheme with the OS (desktop.md: the installer does it).

``python -m tgzr.edge.desktop_common.scheme <window package>`` prints the registration for this OS;
``--register`` before the package writes it for the current user only (Windows: ``HKCU\\Software\\Classes\\tgzr``;
Linux: a ``tgzr-url.desktop`` file and ``xdg-mime``).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

__all__ = ["command", "linux_desktop_entry", "register", "windows_entries"]


def command(package: str) -> list[str]:
    """How the OS should start ``tgzr <link>``: the PyApp executable when there is one, else
    ``package`` (``tgzr.edge.desktop_qt``) with this Python."""
    exe = os.environ.get("PYAPP")
    if exe and exe != "1":
        return [exe]
    return [sys.executable, "-m", package]


def windows_entries(cmd: list[str]) -> dict[str, str]:
    """Registry values (key path under HKCU -> default value)."""
    quoted = " ".join(f'"{c}"' for c in cmd)
    return {
        r"Software\Classes\tgzr": "URL:TGZR",
        r"Software\Classes\tgzr\shell\open\command": f'{quoted} "%1"',
    }


def linux_desktop_entry(cmd: list[str]) -> str:
    return (
        "[Desktop Entry]\nType=Application\nName=TGZR\nNoDisplay=true\n"
        f"Exec={' '.join(cmd)} %u\nMimeType=x-scheme-handler/tgzr;\n"
    )


def register(package: str) -> str:
    cmd = command(package)
    if sys.platform == "win32":
        import winreg

        for key, value in windows_entries(cmd).items():
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, value)
                if key.endswith("tgzr"):
                    winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        return "registered tgzr:// for the current user"
    apps = Path.home() / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "tgzr-url.desktop").write_text(linux_desktop_entry(cmd), encoding="utf-8")
    subprocess.call(["xdg-mime", "default", "tgzr-url.desktop", "x-scheme-handler/tgzr"])
    return f"registered tgzr:// in {apps}"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    write = argv[:1] == ["--register"]
    packages = argv[1:] if write else argv
    if len(packages) != 1:
        print("usage: python -m tgzr.edge.desktop_common.scheme [--register] <window package>", file=sys.stderr)
        return 2
    if write:
        print(register(packages[0]))
        return 0
    cmd = command(packages[0])
    if sys.platform == "win32":
        for key, value in windows_entries(cmd).items():
            print(f"HKCU\\{key} = {value}")
    else:
        print(linux_desktop_entry(cmd))
    return 0


if __name__ == "__main__":
    sys.exit(main())
