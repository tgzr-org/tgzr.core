"""The parent process of ``tgzr.orgs.org run`` (D47).

It starts the org server as a child process (``tgzr.orgs.org serve``) and
stays small: it never imports the org or opens its database. Its jobs:

* forward ``SIGTERM``/``SIGINT`` to the child and exit with the child's exit
  code, so Docker, systemd and Ctrl-C behave as with a single process;
* on ``SIGUSR1`` (sent by the org after it wrote ``.tgzr/module-op.json``),
  stop the child, apply the module change with the installer, append the
  result to ``.tgzr/module-ops.jsonl`` and start the child again. The org
  comes back up whether the change succeeded or was rolled back;
* apply a request left over by a crash before the first start.

Windows has no ``SIGUSR1`` (D47): there the supervisor watches for the
request file instead (it already wakes every ``POLL`` seconds), starts the
org in its own process group and stops it with ``CTRL_BREAK_EVENT``, which
uvicorn handles as a graceful shutdown. This is meant for development orgs:
production orgs run on Linux (Docker, systemd).
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from tgzr.orgs.org.module_ops import SUPERVISOR_ENV, ModuleOp, ModuleOps, OpResult

log = logging.getLogger("tgzr.orgs.org.supervisor")

POLL = 0.2
WINDOWS = os.name == "nt"
# Without SIGUSR1 the org cannot signal us: watch for its request file instead.
POLL_REQUESTS = not hasattr(signal, "SIGUSR1")


class Supervisor:
    def __init__(
        self,
        child_argv: Sequence[str],
        project_dir: str | Path,
        apply: Callable[[ModuleOp], OpResult],
        *,
        stop_timeout: float = 30.0,
        poll_requests: bool = POLL_REQUESTS,
    ):
        self.child_argv = list(child_argv)
        self.ops = ModuleOps(project_dir)
        self.apply = apply
        self.stop_timeout = stop_timeout
        self.poll_requests = poll_requests
        self.child: subprocess.Popen | None = None
        self._stopping: int | None = None  # the signal that asked us to stop
        self._change_requested = False

    # -- signals -------------------------------------------------------------------

    def _on_stop(self, signum: int, _frame: object) -> None:
        self._stopping = signum
        if self.child is not None and self.child.poll() is None:
            if WINDOWS:
                # send_signal(SIGTERM) is TerminateProcess there: ask nicely.
                self.child.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            else:
                self.child.send_signal(signum)

    def _on_change(self, _signum: int, _frame: object) -> None:
        self._change_requested = True

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self._on_stop)
        signal.signal(signal.SIGINT, self._on_stop)
        if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl-Break
            signal.signal(signal.SIGBREAK, self._on_stop)  # type: ignore[attr-defined]
        if hasattr(signal, "SIGUSR1"):
            signal.signal(signal.SIGUSR1, self._on_change)

    # -- child ---------------------------------------------------------------------

    def _start_child(self) -> None:
        env = os.environ | {SUPERVISOR_ENV: str(os.getpid())}
        log.info("starting the org: %s", " ".join(self.child_argv))
        # Own session (process group on Windows): a terminal's Ctrl-C reaches
        # only the supervisor, which forwards it once (a second SIGINT would
        # make uvicorn force-quit).
        if WINDOWS:
            flags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            self.child = subprocess.Popen(self.child_argv, env=env, creationflags=flags)
        else:
            self.child = subprocess.Popen(self.child_argv, env=env, start_new_session=True)

    def _stop_child(self) -> int:
        assert self.child is not None
        if self.child.poll() is None:
            if WINDOWS:
                self.child.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            else:
                self.child.terminate()
            try:
                self.child.wait(self.stop_timeout)
            except subprocess.TimeoutExpired:
                log.warning("the org did not stop within %ss: killing it", self.stop_timeout)
                self.child.kill()
        return self.child.wait()

    # -- changes -------------------------------------------------------------------

    def apply_pending(self) -> OpResult | None:
        op = self.ops.pending()
        if op is None:
            return None
        if op.id in self.ops.done_ids():  # crashed after recording, before clearing
            self.ops.clear_request(op.id)
            return None
        log.info("applying module change %s: %s", op.id, op.describe())
        result = self.apply(op)
        self.ops.append_result(result)
        self.ops.clear_request(op.id)
        if result.ok:
            log.info("module change %s done", op.id)
        else:
            log.error("module change %s failed: %s", op.id, result.error)
        return result

    # -- main loop -----------------------------------------------------------------

    def run(self) -> int:
        """Supervise until the org stops for good. Returns the child's return
        code: negative ``-N`` when it ended on signal ``N`` (uvicorn re-raises
        the SIGTERM it handled), as :class:`subprocess.Popen` reports it."""
        while True:
            self._change_requested = False
            self.apply_pending()
            if self._stopping is not None:
                # Stopped while applying: end as if killed by that signal.
                return 1 if WINDOWS else -self._stopping
            self._start_child()
            assert self.child is not None
            while True:
                code = self.child.poll()
                if code is not None:
                    if self._change_requested and self._stopping is None:
                        break  # it stopped while we were about to stop it
                    return code
                if self._stopping is not None:
                    try:
                        return self.child.wait(self.stop_timeout)
                    except subprocess.TimeoutExpired:
                        self.child.kill()
                        return self.child.wait()
                if self.poll_requests and not self._change_requested and self.ops.request_path.exists():
                    self._change_requested = True
                if self._change_requested:
                    if self.ops.pending() is None:
                        self._change_requested = False  # spurious signal
                        continue
                    log.info("module change requested: stopping the org")
                    self._stop_child()
                    break
                time.sleep(POLL)


def run_supervised(child_argv: Sequence[str], project_dir: str | Path, apply: Callable[[ModuleOp], OpResult]) -> int:
    """Supervise, then end like the org did: same exit code, or killed by the
    same signal (what Docker, systemd and shells expect from a single process)."""
    sup = Supervisor(child_argv, project_dir, apply)
    sup.install_signal_handlers()
    code = sup.run()
    if code < 0 and not WINDOWS:
        try:
            signal.signal(-code, signal.SIG_DFL)
        except (OSError, ValueError):
            # SIGKILL and SIGSTOP cannot be handled, so not re-raised either (the org was
            # killed after stop_timeout): end with the shell's code for it.
            return 128 - code
        os.kill(os.getpid(), -code)
        time.sleep(1)  # the signal is delivered before this returns
        return 128 - code
    return code
