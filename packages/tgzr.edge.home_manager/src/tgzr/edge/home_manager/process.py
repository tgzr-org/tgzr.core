"""Detached child processes, shared by the launcher (starting a client) and
the client (restarting through the launcher). There is never a pipe."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path


def spawn_detached(
    cmd: Sequence[str],
    *,
    log_path: Path,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> subprocess.Popen:
    """Start ``cmd`` in its own session (process group on Windows) with stdin
    closed and stdout/stderr appended to ``log_path``. ``env`` is added to
    the current environment (``VIRTUAL_ENV`` is dropped: the child picks its
    own interpreter)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    full_env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    full_env.update(env or {})
    kwargs: dict = {}
    if sys.platform == "win32":
        # A hidden console (not DETACHED_PROCESS): its console children open no window either.
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True

    with open(log_path, "ab") as log:
        return subprocess.Popen(  # noqa: S603
            list(cmd),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=full_env,
            cwd=cwd,
            close_fds=True,
            **kwargs,
        )


def _is_zombie(pid: int) -> bool:
    """Whether ``pid`` has exited but was not collected by its parent yet
    (Linux only: read from ``/proc``; ``False`` where that is not known)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    # "pid (comm) state ...": comm may hold spaces and parentheses.
    return stat.rpartition(")")[2].split()[:1] == ["Z"]


def pid_alive(pid: int) -> bool:
    """Whether process ``pid`` still runs. A process that exited while its
    parent has not collected it (a zombie) is not alive."""
    if pid <= 0:
        return False
    if sys.platform == "win32":  # pragma: no cover
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie child of ours still answers kill(0): reap it if we can.
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        # Not our child. If it exited and its parent (a launcher that stays
        # open) has not collected it, it is a zombie: not running.
        return not _is_zombie(pid)


def stop_process(pid: int, timeout: float = 10.0) -> bool:
    """Ask process ``pid`` to stop (SIGTERM), then kill it (SIGKILL) if it is
    still alive after ``timeout``. ``True`` once it has exited. On Windows
    both steps are TerminateProcess."""
    if not pid_alive(pid):
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    if wait_pid(pid, timeout):
        return True
    try:
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except ProcessLookupError:
        return True
    return wait_pid(pid, 5.0)


def wait_pid(pid: int, timeout: float, interval: float = 0.1) -> bool:
    """Wait until process ``pid`` has exited; ``False`` on timeout."""
    deadline = time.monotonic() + timeout
    while pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(interval)
    return True
