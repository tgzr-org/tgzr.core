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

__all__ = ["DESKTOPS", "InstallLock", "SplashProcess", "install", "installed", "main", "wants_console"]

# The desktop's packages: one per window. Which one is baked in the executable (build.py).
DESKTOPS = {"qt": "tgzr.edge.desktop_qt", "rust": "tgzr.edge.desktop_rust"}
DEFAULT_INDEX = "https://pi.public.tgzr.net/tgzr/beta/+simple/"
# The desktop's commands (tgzr.edge.desktop_common.cli.AGENT_COMMANDS, which cannot be imported yet)
# and the launcher's own "self update": they print to a console, never behind a splash.
CONSOLE_COMMANDS = frozenset({"agent", "signin", "signout", "envs", "approve", "managed-by", "reactors", "self"})
CONSOLE_FLAGS = frozenset({"--headless", "--web", "-h", "--help"})
HEARTBEAT = 2.0  # seconds between touches of the install lock
STALE_AFTER = 60.0  # a lock not touched for this long belongs to a dead install

Progress = Callable[[str], None]


def own_version() -> str:
    from ._version import __version__

    return __version__


def installed(dist: str) -> str | None:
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
    rest = without_home(argv)
    return bool(rest) and rest[0] in CONSOLE_COMMANDS or any(a in CONSOLE_FLAGS for a in rest)


def without_home(argv: Sequence[str]) -> list[str]:
    """``argv`` without ``--home-dir PATH``, which may come before a command
    (tgzr.edge.desktop_common.cli.split_home)."""
    rest: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
        elif arg == "--home-dir":
            skip = True
        elif not arg.startswith("--home-dir="):
            rest.append(arg)
    return rest


def log_file() -> Path:
    return Path(sys.prefix) / "tgzr-install.log"


def target_python() -> str:
    """The environment's python (uv cannot query pythonw.exe, which has no stdout)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    return str(exe)


def install_command(desktop: str, version: str, index_url: str, find_links: Sequence[str]) -> list[str]:
    from uv import find_uv_bin

    cmd = [find_uv_bin(), "pip", "install", "--python", target_python(), f"{desktop}=={version}"]
    cmd += ["--compile-bytecode"]  # here, behind the splash, not at the desktop's first start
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
    if line.startswith("Installed ") and " packages" in line:  # uv compiles next, silently
        return line.split(" in ", 1)[0] + ", compiling..."
    return line


def _no_window() -> dict[str, object]:
    """Popen flags: no console window flashing from the GUI launcher on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def run_uv(cmd: Sequence[str], progress: Progress, log: Path) -> int:
    """Run uv, giving each output line to ``progress`` and to the log."""
    flags = _no_window()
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
    desktop: str,
    version: str,
    index_url: str,
    find_links: Sequence[str],
    progress: Progress,
    *,
    log: Path | None = None,
    command: Callable[[str, str, str, Sequence[str]], list[str]] | None = None,
    poll: float = 1.0,
) -> int:
    """Install ``desktop`` (its package) at ``version`` (0: done, or done by another launcher meanwhile)."""
    log = log or log_file()
    lock = InstallLock(log.with_name(log.name + ".lock"))
    waiting = False
    while not lock.acquire():
        if not waiting:
            progress("Waiting for another TGZR install...")
            waiting = True
        time.sleep(poll)
        if installed(desktop) == version:
            return 0
    try:
        if installed(desktop) == version:
            return 0
        progress(f"Installing {desktop} {version}")
        build = command or install_command  # looked up now (tests replace it)
        return run_uv(build(desktop, version, index_url, find_links), progress, log)
    finally:
        lock.release()


class SplashProcess:
    """The splash in its own process (see :mod:`.splash`), fed through its stdin: it keeps
    spinning while the desktop starts here, and closes when told or when this process ends."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc

    @classmethod
    def start(cls, version: str, log: Path, command: Sequence[str] | None = None) -> SplashProcess | None:
        """The shown splash, or None (no Tk, no display: use the console)."""
        cmd = list(command or [sys.executable, "-m", "tgzr.edge.bootstrap.splash", version, str(log)])
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **_no_window(),  # type: ignore[arg-type]
            )
        except OSError:
            return None
        assert proc.stdout is not None
        if proc.stdout.readline().strip() != "ready":
            proc.wait()
            return None
        return cls(proc)

    def _send(self, kind: str, text: str = "") -> None:
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write(f"{kind} {text}".rstrip().replace("\n", " ") + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass  # the splash was closed: nothing to show it on

    def progress(self, line: str) -> None:
        self._send("line", line)

    def started(self) -> None:
        """Installed: the splash waits for the desktop's window."""
        self._send("start")

    def failed(self, last: str) -> None:
        """Show the failure, and wait until the user closes it."""
        self._send("fail", last or "uv gave no message")
        self.close()
        self.proc.wait()

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass


def when_shown(callback: Callable[[], object]) -> None:
    """Call ``callback`` once the desktop's window is shown (tgzr.edge.desktop_common.startup)."""
    try:
        from tgzr.edge.desktop_common import startup
    except ImportError:  # a desktop without the hook: the callback runs when it returns
        return
    startup.when_shown(callback)


def run_desktop(desktop: str, argv: Sequence[str]) -> int:
    """``python -m <desktop>`` in this process."""
    sys.argv = ["tgzr", *argv]
    runpy.run_module(desktop, run_name="__main__", alter_sys=True)
    return 0


def _console_progress(line: str) -> None:
    if sys.stderr is not None:  # None under pythonw
        print(f"tgzr: {line}", file=sys.stderr, flush=True)


def main(
    window: str,
    index_url: str | None = None,
    find_links: Sequence[str] = (),
    argv: Sequence[str] | None = None,
) -> int:
    """The executable's entry point (PyApp's ``PYAPP_EXEC_CODE``, built by build.py).
    ``window``: the desktop window this executable is for, ``"qt"`` or ``"rust"``."""
    desktop = DESKTOPS[window]
    argv = list(sys.argv[1:] if argv is None else argv)
    index = index_url or os.environ.get("TGZR_INDEX_URL") or DEFAULT_INDEX
    links = [*find_links, *os.environ.get("TGZR_FIND_LINKS", "").split()]
    if without_home(argv) == ["self", "update"]:  # before the desktop: its files are replaced
        from .update import self_update

        return self_update(desktop, index, links)
    version = own_version()
    if installed(desktop) == version:
        return run_desktop(desktop, argv)
    if not wants_console(argv) and (splash := SplashProcess.start(version, log_file())) is not None:
        return _with_splash(splash, desktop, version, index, links, argv)
    _console_progress(f"first start: installing TGZR {version} (log: {log_file()})")
    code = install(desktop, version, index, links, _console_progress)
    if code != 0:
        _console_progress(f"the install failed (exit code {code}): see {log_file()}")
        return code
    if installed(desktop) != version:
        _console_progress(f"{desktop} {version} is still not installed: see {log_file()}")
        return 1
    return run_desktop(desktop, argv)


def _with_splash(
    splash: SplashProcess, desktop: str, version: str, index: str, links: Sequence[str], argv: list[str]
) -> int:
    """Install behind the splash, which stays until the desktop's window is shown."""
    last = ""

    def progress(line: str) -> None:
        nonlocal last
        last = line
        splash.progress(line)

    try:
        code = install(desktop, version, index, links, progress)
    except Exception as e:  # noqa: BLE001 - shown on the splash
        code, last = 1, f"error: {e}"
    if code == 0 and installed(desktop) != version:
        code, last = 1, f"{desktop} {version} is still not installed"
    if code != 0:
        splash.failed(last)
        return code
    splash.started()
    when_shown(splash.close)
    try:
        return run_desktop(desktop, argv)
    finally:
        splash.close()  # the desktop returned before its window (handed over, an error)
