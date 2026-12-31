"""The window's program: where it is, whether this computer can run it, and talking to it
(one JSON command per line on its standard input, one JSON event per line on its output)."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["CannotShow", "Program", "find_program", "missing_libraries", "show_error"]

NAME = "tgzr-desktop-window" + (".exe" if sys.platform == "win32" else "")
ENV_PROGRAM = "TGZR_DESKTOP_WINDOW"  # development: the program to run
WEBVIEW2_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"
LINUX_LIBRARIES = {"libwebkit2gtk-4.1.so.0": "WebKitGTK 4.1", "libgtk-3.so.0": "GTK 3"}


class CannotShow(Exception):
    """The window cannot open here; the message says what to do."""


def find_program() -> Path:
    """The program shipped in this package's wheel, or ``TGZR_DESKTOP_WINDOW``."""
    if given := os.environ.get(ENV_PROGRAM):
        path = Path(given).expanduser()
        if not path.is_file():
            raise CannotShow(f"{ENV_PROGRAM} names no file: {path}")
        return path
    path = Path(__file__).parent / "bin" / NAME
    if not path.is_file():
        raise CannotShow(
            "This tgzr.edge.desktop_rust has no window program (a development install).\n"
            f"Build it (packages/tgzr.edge.desktop_rust/README.md), or name one with {ENV_PROGRAM}."
        )
    return path


def missing_libraries(load: Callable[[str], Any] = ctypes.CDLL) -> list[str]:
    """What the window needs from a Linux system and does not find."""
    if not sys.platform.startswith("linux"):
        return []
    missing = []
    for file, name in LINUX_LIBRARIES.items():
        try:
            load(file)
        except OSError:
            missing.append(name)
    return missing


def linux_help(missing: list[str]) -> str:
    return (
        f"The TGZR window needs {' and '.join(missing)}, which this computer does not have.\n\n"
        "Ubuntu, Debian:  sudo apt install libwebkit2gtk-4.1-0\n"
        "Fedora, Rocky and RHEL 10 (with EPEL):  sudo dnf install webkit2gtk4.1\n\n"
        "Rocky and RHEL 8 and 9 do not have it: use the TGZR desktop with the Qt window there."
    )


WINDOWS_HELP = (
    "The TGZR window needs Microsoft's WebView2, which this computer does not have.\n\n"
    f"Install it from {WEBVIEW2_PAGE}, then start TGZR again."
)


def show_error(text: str) -> None:
    """On the terminal, and in a dialog: TGZR has no window of its own to say it in."""
    if sys.stderr is not None:
        print(f"tgzr: {text}", file=sys.stderr, flush=True)
    try:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(None, text, "TGZR", 0x10)  # MB_ICONERROR
        else:
            import tkinter
            from tkinter import messagebox

            root = tkinter.Tk()
            root.withdraw()
            messagebox.showerror("TGZR", text)
            root.destroy()
    except Exception:  # noqa: BLE001, S110 - no display, no Tk: the terminal had it
        pass


class Program:
    """The running program. ``on_event(event)`` is called from its reading thread; the last
    one is ``{"event": "ended", "code": <exit code>}``."""

    def __init__(self, path: Path, on_event: Callable[[dict[str, Any]], None], *, downloads: Path) -> None:
        self.on_event = on_event
        own_group: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}  # a Ctrl-C in the terminal is for TGZR, which then quits
        )
        self.process = subprocess.Popen(  # noqa: S603 - our own program
            [str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, **own_group
        )
        self.send({"do": "start", "downloads": str(downloads)})
        threading.Thread(target=self._read, name="tgzr-window", daemon=True).start()

    def send(self, command: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        try:
            self.process.stdin.write(json.dumps(command).encode() + b"\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # it ended: "ended" says so

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # a library's own message
            if isinstance(event, dict):
                self.on_event(event)
        self.on_event({"event": "ended", "code": self.process.wait()})

    def close(self, timeout: float = 5.0) -> None:
        """End it: its input ends, and so does it."""
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
