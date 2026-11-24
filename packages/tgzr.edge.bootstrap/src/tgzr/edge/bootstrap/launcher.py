"""Install the desktop on the first run, then start it (see the package README).

Standard library only: this runs before anything else of TGZR is installed.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import os
import runpy
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

__all__ = ["DESKTOP", "InstallLock", "install", "installed", "main", "wants_console"]

DESKTOP = "tgzr.edge.desktop"
DEFAULT_INDEX = "https://pi.alpha.tgzr.net/tgzr/beta/+simple/"
# The desktop's commands (tgzr.edge.desktop.cli.AGENT_COMMANDS, which cannot be imported yet)
# and PyApp's "self": they print to a console, never behind a splash.
CONSOLE_COMMANDS = frozenset({"agent", "signin", "signout", "run", "python", "envs", "approve", "managed-by", "self"})
CONSOLE_FLAGS = frozenset({"--headless", "--web", "-h", "--help"})
HEARTBEAT = 2.0  # seconds between touches of the install lock
STALE_AFTER = 60.0  # a lock not touched for this long belongs to a dead install

Progress = Callable[[str], None]


def own_version() -> str:
    from ._version import __version__

    return __version__


def installed(dist: str = DESKTOP) -> str | None:
    """The installed version of ``dist``, or None."""
    importlib.invalidate_caches()
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def wants_console(argv: Sequence[str], environ: dict[str, str] | None = None) -> bool:
    """A command or a headless use: progress goes to the console, not to a splash."""
    env = os.environ if environ is None else environ
    if env.get("TGZR_NO_SPLASH", "").strip().lower() in ("1", "true", "yes"):
        return True
    rest: list[str] = []
    skip = False
    for arg in argv:  # --home-dir PATH may come before a command (tgzr.edge.desktop.cli.split_home)
        if skip:
            skip = False
        elif arg == "--home-dir":
            skip = True
        elif not arg.startswith("--home-dir="):
            rest.append(arg)
    return bool(rest) and rest[0] in CONSOLE_COMMANDS or any(a in CONSOLE_FLAGS for a in rest)


def log_file() -> Path:
    return Path(sys.prefix) / "tgzr-install.log"


def target_python() -> str:
    """The environment's python (uv cannot query pythonw.exe, which has no stdout)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    return str(exe)


def install_command(version: str, index_url: str, find_links: Sequence[str]) -> list[str]:
    from uv import find_uv_bin

    cmd = [find_uv_bin(), "pip", "install", "--python", target_python(), f"{DESKTOP}=={version}"]
    cmd += ["--index-url", index_url]
    for fl in find_links:
        cmd += ["--find-links", fl]
    return cmd


class InstallLock:
    """One install at a time for this environment: a file created exclusively and touched
    while the install runs; one not touched for :data:`STALE_AFTER` seconds is taken over."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._stop = threading.Event()

    def acquire(self) -> bool:
        try:
            if time.time() - self.path.stat().st_mtime > STALE_AFTER:
                self.path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        self._stop.clear()
        threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _beat(self) -> None:
        while not self._stop.wait(HEARTBEAT):
            try:
                os.utime(self.path)
            except OSError:
                return

    def release(self) -> None:
        self._stop.set()
        self.path.unlink(missing_ok=True)


def friendly(line: str) -> str:
    """uv's line as the user sees it: its environment path means it starts resolving."""
    if line.startswith("Using Python"):
        return "Resolving packages..."
    return line


def run_uv(cmd: Sequence[str], progress: Progress, log: Path) -> int:
    """Run uv, giving each output line to ``progress`` and to the log."""
    flags: dict[str, object] = {}
    if sys.platform == "win32":
        flags["creationflags"] = subprocess.CREATE_NO_WINDOW  # no console flashing from the GUI launcher
    with open(log, "a", encoding="utf-8") as out:
        out.write(f"\n$ {' '.join(cmd)}\n")
        try:
            proc = subprocess.Popen(
                list(cmd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                **flags,  # type: ignore[arg-type]
            )
        except OSError as e:
            out.write(f"{e}\n")
            progress(f"uv could not start: {e}")
            return 1
        assert proc.stdout is not None
        for line in proc.stdout:
            out.write(line)
            out.flush()
            if line.strip():
                progress(friendly(line.strip()))
        return proc.wait()


def install(
    version: str,
    index_url: str,
    find_links: Sequence[str],
    progress: Progress,
    *,
    log: Path | None = None,
    command: Callable[[str, str, Sequence[str]], list[str]] | None = None,
    poll: float = 1.0,
) -> int:
    """Install the desktop at ``version`` (0: done, or done by another launcher meanwhile)."""
    log = log or log_file()
    lock = InstallLock(log.with_name(log.name + ".lock"))
    waiting = False
    while not lock.acquire():
        if not waiting:
            progress("Waiting for another TGZR install...")
            waiting = True
        time.sleep(poll)
        if installed() == version:
            return 0
    try:
        if installed() == version:
            return 0
        progress(f"Installing {DESKTOP} {version}")
        build = command or install_command  # looked up now (tests replace it)
        return run_uv(build(version, index_url, find_links), progress, log)
    finally:
        lock.release()


def run_desktop(argv: Sequence[str]) -> int:
    """``python -m tgzr.edge.desktop`` in this process."""
    sys.argv = ["tgzr", *argv]
    runpy.run_module(DESKTOP, run_name="__main__", alter_sys=True)
    return 0


def _console_progress(line: str) -> None:
    if sys.stderr is not None:  # None under pythonw
        print(f"tgzr: {line}", file=sys.stderr, flush=True)


def main(
    index_url: str | None = None,
    find_links: Sequence[str] = (),
    argv: Sequence[str] | None = None,
) -> int:
    """The executable's entry point (PyApp's ``PYAPP_EXEC_CODE``, built by build.py)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    version = own_version()
    if installed() == version:
        return run_desktop(argv)
    index = index_url or os.environ.get("TGZR_INDEX_URL") or DEFAULT_INDEX
    links = [*find_links, *os.environ.get("TGZR_FIND_LINKS", "").split()]

    def work(progress: Progress) -> int:
        return install(version, index, links, progress)

    code: int | None = None
    if not wants_console(argv):
        try:
            from .splash import Splash

            splash = Splash(version, log_file())
        except Exception:  # noqa: BLE001 - no Tk or no display: the console instead
            splash = None
        if splash is not None:
            code = splash.run(work)
    if code is None:
        _console_progress(f"first start: installing TGZR {version} (log: {log_file()})")
        code = work(_console_progress)
        if code != 0:
            _console_progress(f"the install failed (exit code {code}): see {log_file()}")
    if code != 0:
        return code
    if installed() != version:
        _console_progress(f"{DESKTOP} {version} is still not installed: see {log_file()}")
        return 1
    return run_desktop(argv)
