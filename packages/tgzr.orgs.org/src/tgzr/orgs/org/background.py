"""Background tasks of modules (module API 3.2): code that runs while the org is up.

A module declares one with ``@module.background()``. The org runs it in a thread of its own
between :meth:`Org.start` and :meth:`Org.stop`: with the server, never for the command line
(``migrate``, ``modules check``...) nor in a test that does not start the org.

A task that raises (``sys.exit()`` too) does not disturb the org: it is logged and started again
after a delay (1 s, 2 s, 4 s... at most :data:`BACKOFF_MAX`), and ``/health`` is degraded meanwhile.
A task that returns is done until the next start of the org. One that does not stop with the org
can no longer use it (:class:`~tgzr.orgs.org.modules.context.OrgStopped`).

The log says which exceptions, and where in the code, never their messages: a task talks to other
systems, and an address in a message may hold a password.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from tgzr.orgs.org.auth import Principal
from tgzr.orgs.org.modules.context import BackgroundCtx, BackgroundGate

if TYPE_CHECKING:
    from collections.abc import Iterable

    from tgzr.orgs.org.bus import CommandBus
    from tgzr.orgs.org.modules.api import BackgroundSpec

__all__ = ["BACKOFF_MAX", "BackgroundTasks"]

log = logging.getLogger(__name__)

BACKOFF_MAX = 60.0  # seconds between two starts of a task that keeps failing
SETTLED = 60.0  # a task that runs this long has recovered: its past failures no longer count
STOP_TIMEOUT = 5.0  # seconds the org waits, in all, for its tasks when it stops


@dataclass
class _Task:
    spec: BackgroundSpec
    status: Literal["stopped", "running", "retrying", "finished"] = "stopped"
    attempts: int = 0  # failures in a row
    last_error: str | None = None  # the exception's type only: /health is public
    started: float = 0.0  # monotonic, its last start
    thread: threading.Thread | None = field(default=None, repr=False)
    gate: BackgroundGate = field(default_factory=BackgroundGate, repr=False)

    def failures(self) -> int:
        """Failures in a row, 0 once it has recovered."""
        recovered = self.status == "running" and time.monotonic() - self.started >= SETTLED
        return 0 if recovered else self.attempts


def _where(exc: BaseException) -> str:
    """The exception and what caused it: their types and the lines they went through, no message."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}\n{''.join(traceback.format_tb(current.__traceback__))}".rstrip())
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return "\ncaused by ".join(parts)


class BackgroundTasks:
    """Every module's background tasks, in one org process."""

    def __init__(self, bus: CommandBus, specs: Iterable[BackgroundSpec], *, backoff_base: float = 1.0) -> None:
        self.bus = bus
        self.backoff_base = backoff_base
        self._tasks = {spec.full_name: _Task(spec) for spec in specs}
        self._stopping = threading.Event()

    def start(self) -> None:
        # A new event and gate at each start: a task that outlived the last stop keeps its own, closed.
        self._stopping = threading.Event()
        for name, task in self._tasks.items():
            task.status, task.attempts, task.last_error, task.started = "running", 0, None, time.monotonic()
            task.gate = BackgroundGate()
            task.thread = threading.Thread(
                target=self._run, args=(task, self._stopping, task.gate), name=f"tgzr-background-{name}", daemon=True
            )
            task.thread.start()

    def stop(self) -> None:
        self._stopping.set()
        deadline = time.monotonic() + STOP_TIMEOUT
        for name, task in self._tasks.items():
            if task.thread is None:
                continue
            task.thread.join(timeout=max(0.0, deadline - time.monotonic()))
            if task.thread.is_alive():
                log.warning("background task %s did not stop: it must return when ctx.stopping is set", name)
            task.thread = None
            task.status = "stopped"
        # From here no task can write any more, those that did not stop included.
        deadline = time.monotonic() + STOP_TIMEOUT
        for name, task in self._tasks.items():
            if not task.gate.close(max(0.0, deadline - time.monotonic())):
                log.warning("background task %s: a command still runs while the org stops", name)

    def status(self) -> dict[str, dict[str, Any]]:
        return {
            name: {"status": t.status, "attempts": n, "last_error": t.last_error if n else None}
            for name, t in self._tasks.items()
            for n in (t.failures(),)
        }

    def _run(self, task: _Task, stopping: threading.Event, gate: BackgroundGate) -> None:
        spec = task.spec
        # Acts as the module itself, like its reactions: any of ITS commands, nothing else.
        principal = Principal(
            issuer="org",
            subject=f"background:{spec.full_name}",
            app="org",
            permissions=frozenset({f"{spec.module}:*"}),
            kind="system",
        )
        while not stopping.is_set():
            task.started = time.monotonic()
            try:
                spec.handler(BackgroundCtx(self.bus.module_context(spec.module), principal, stopping, gate))
            except BaseException as exc:  # noqa: BLE001 - SystemExit would end the thread, unseen
                if stopping.is_set():
                    return
                task.attempts = task.failures() + 1
                task.last_error = type(exc).__name__
                task.status = "retrying"
                delay = min(self.backoff_base * 2 ** min(task.attempts - 1, 16), BACKOFF_MAX)
                log.error(
                    "background task %s failed; starting it again in %.0f s: %s", spec.full_name, delay, _where(exc)
                )
                if stopping.wait(delay):
                    return
                task.status = "running"
            else:
                if not stopping.is_set():
                    task.status, task.attempts, task.last_error = "finished", 0, None
                return
