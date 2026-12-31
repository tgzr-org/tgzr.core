"""``tgzr self update``: the newest TGZR in the executable's environment, with the same window.

The launcher does it, not PyApp: PyApp's own update installs the version baked in the executable
again. After an update, the executable starts what its environment holds.

Standard library only: nothing of TGZR may be loaded while its files are replaced.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from . import launcher

__all__ = ["Told", "running_here", "self_update", "update_command"]

BOOTSTRAP = "tgzr.edge.bootstrap"
RUNNING = "TGZR is running: quit it (the tray's Quit), then update again."


class Told:
    """Where the update says things: the terminal, else (Windows: no console) the splash, and a
    dialog for the last word."""

    def __init__(self, version: str) -> None:
        self.splash = None if sys.stderr is not None else launcher.SplashProcess.start(version, launcher.log_file())

    def progress(self, line: str) -> None:
        if self.splash is not None:
            self.splash.progress(line)
        else:
            launcher._console_progress(line)

    def end(self, text: str) -> None:
        if self.splash is not None:
            self.splash.close()
        if sys.stderr is None and sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "TGZR", 0x40)  # MB_ICONINFORMATION
        else:
            launcher._console_progress(text)


def _programs() -> list[tuple[int, str]]:
    """(pid, program as it was started) of the processes this user may look at. The environment is
    a virtual one: the file that runs may be another Python's (Linux), its own only starts it."""
    found: list[tuple[int, str]] = []
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel, pids, size = ctypes.windll.kernel32, (wintypes.DWORD * 8192)(), wintypes.DWORD()
        kernel.OpenProcess.restype = wintypes.HANDLE
        ctypes.windll.psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(size))
        for pid in pids[: size.value // ctypes.sizeof(wintypes.DWORD)]:
            handle = wintypes.HANDLE(kernel.OpenProcess(0x1000, False, pid))  # QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            name, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
                found.append((pid, name.value))
            kernel.CloseHandle(handle)
    else:
        for entry in Path("/proc").glob("[0-9]*"):
            try:
                started = (entry / "cmdline").read_bytes().split(b"\0")[0]
                found.append((int(entry.name), os.fsdecode(started)))
            except OSError:
                continue
    return found


def running_here(prefix: str | None = None, programs: Callable[[], list[tuple[int, str]]] = _programs) -> bool:
    """Another process runs this environment's Python: a desktop, an agent, an org client."""

    def plain(path: str) -> str:  # not realpath of the program: it is a link out of the environment
        return os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path)))

    base = plain(os.path.join(prefix or sys.prefix, ""))
    return any(
        pid not in (os.getpid(), os.getppid()) and os.path.isabs(exe) and plain(exe).startswith(base)
        for pid, exe in programs()
    )


def update_command(uv: str, desktop: str, index_url: str, find_links: Sequence[str]) -> list[str]:
    cmd = [uv, "pip", "install", "--python", launcher.target_python(), "--upgrade", BOOTSTRAP, desktop]
    cmd += ["--compile-bytecode", "--index-url", index_url]
    for link in find_links:
        cmd += ["--find-links", link]
    return cmd


def self_update(desktop: str, index_url: str, find_links: Sequence[str]) -> int:
    before = launcher.installed(BOOTSTRAP)
    told = Told(before or "")
    if running_here():
        told.end(RUNNING)
        return 1
    log = launcher.log_file()
    lock = launcher.InstallLock(log.with_name(log.name + ".lock"))
    if not lock.acquire():
        told.end("Another TGZR install is running: wait for its end, then update again.")
        return 1
    try:
        with tempfile.TemporaryDirectory(prefix="tgzr-update-", ignore_cleanup_errors=True) as folder:
            from uv import find_uv_bin

            # A copy: uv may replace itself, which Windows refuses while it runs.
            uv = shutil.copy2(find_uv_bin(), folder)
            told.progress("looking for the newest TGZR")
            code = launcher.run_uv(update_command(str(uv), desktop, index_url, find_links), told.progress, log)
    except Exception as e:  # noqa: BLE001 - said to the user
        code = 1
        told.progress(f"error: {e}")
    finally:
        lock.release()
    if code != 0:
        told.end(f"The update failed (exit code {code}): see {log}")
        return code
    after = launcher.installed(BOOTSTRAP)
    told.end(f"TGZR {after} is already the newest." if after == before else f"TGZR {before} is now TGZR {after}.")
    return 0
