"""Quitting TGZR (desktop.md "Closing and quitting"): the "Closing TGZR" window.

The tray's Quit asks the agent to stop (``POST /shutdown``): it stops every org client at
the same time, then itself. The desktop process stays until the agent's process has
exited, so a TGZR started next finds nothing left to wait for. Meanwhile this window lists
the orgs still closing (the agent's ``closing`` events) and prints the same to the
terminal, if any. **Close now** (or a Ctrl-C in the terminal) kills the org clients
instead: their apps' shutdown handlers do not run. Runs (DCC sessions...) are left alone.
"""

from __future__ import annotations

import socket
import sys
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QSocketNotifier, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from tgzr.edge.home_manager import pid_alive

__all__ = ["ClosingWindow", "InterruptWatch", "agent_pid", "say", "watch_interrupts"]

_STATES = {"stopping": "closing…", "stopped": "closed"}


def say(text: str) -> None:
    """A line for the terminal the desktop was started from (none: nothing)."""
    if sys.stderr is not None:
        print(f"tgzr: {text}", file=sys.stderr, flush=True)


def agent_pid(home: Any) -> int | None:
    """The pid of this home's running agent, None when none runs."""
    from tgzr.edge.agent.server import instance

    found = instance(home)
    return found.pid if found is not None else None


class _Exited(QObject):
    exited = Signal()


def wait_exit(pid: int, stop: threading.Event, interval: float = 0.1) -> bool:
    """Wait until process ``pid`` has exited (True), or ``stop`` is set (False)."""
    while pid_alive(pid):
        if stop.wait(interval):
            return False
    return True


class ClosingWindow(QWidget):
    """What TGZR still waits for while it quits; quits the application once the agent exited."""

    def __init__(
        self,
        client: Any,
        events: Any,
        pid: int,
        *,
        forced: bool = False,
        wait: Callable[[int, threading.Event], bool] = wait_exit,
        quit_app: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.client = client
        self.events = events
        self.pid = pid
        self.quit_app = quit_app
        self.forced = False
        self.states: dict[str, str] = {}  # org -> stopping | stopped
        self.names: dict[str, str] = {}
        self._stop_wait = threading.Event()
        self.setWindowTitle("Closing TGZR")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        self.title = QLabel("Closing TGZR…")
        self.title.setStyleSheet("font-weight: bold")
        self.orgs = QLabel("Stopping the org clients…")
        self.orgs.setTextFormat(Qt.TextFormat.PlainText)
        self.close_now = QPushButton("Close now")
        self.close_now.setToolTip("Kill the org clients without letting them finish (unsaved changes may be lost)")
        self.close_now.clicked.connect(self.force)
        layout.addWidget(self.title)
        layout.addWidget(self.orgs)
        layout.addWidget(self.close_now)
        events.received.connect(self.on_event)
        self._exited = _Exited()
        self._exited.exited.connect(self.finish)
        threading.Thread(target=self._wait, args=(wait,), name="tgzr-wait-agent", daemon=True).start()
        if forced:
            self._mark_forced()
            say("closing TGZR: killing the org clients (runs are left alone; Ctrl-C again: quit now)")
        else:
            say("closing TGZR: waiting for the org clients to stop (Ctrl-C kills them)")

    def _wait(self, wait: Callable[[int, threading.Event], bool]) -> None:
        if wait(self.pid, self._stop_wait):
            self._exited.exited.emit()

    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        if name != "closing":
            return
        for row in payload.get("orgs") or []:
            org, state = str(row.get("org")), str(row.get("state"))
            self.names[org] = str(row.get("name") or org)
            if self.states.get(org) != state:
                self.states[org] = state
                say(f"{self.names[org]}: {_STATES.get(state, state)}")
        self.show_states()
        if payload.get("done"):
            self.title.setText("Every org is closed: TGZR stops…")
            say("every org is closed")

    def show_states(self) -> None:
        lines = [f"{self.names[o]}: {_STATES.get(s, s)}" for o, s in self.states.items()]
        self.orgs.setText("\n".join(lines) or "No org client was running.")

    def force(self) -> None:
        """Close now, or a Ctrl-C: kill the org clients; once forced, quit without waiting."""
        if self.forced:
            say("quitting without waiting for the agent")
            self.finish()
            return
        self._mark_forced()
        say("killing the org clients (runs are left alone; Ctrl-C again: quit now)")
        try:
            self.client.shutdown(force=True)
        except Exception as e:  # noqa: BLE001 - the agent is already gone: nothing to kill
            say(f"the agent did not answer: {e}")

    def _mark_forced(self) -> None:
        self.forced = True
        self.close_now.setText("Quit without waiting")
        self.close_now.setToolTip("Quit the desktop now; the agent ends by itself")

    def finish(self) -> None:
        self._stop_wait.set()
        self.events.stop()
        self.hide()
        (self.quit_app or QApplication.quit)()


class InterruptWatch:
    """Calls ``on_interrupt`` in the GUI thread on each SIGINT (a Ctrl-C in the terminal),
    until :meth:`close` puts the previous handler back. Main thread only.

    Qt's event loop runs no Python code while it waits, so Python's own handler would only
    run at the next callback: the signal also writes to a socket (``set_wakeup_fd``) whose
    notifier wakes the event loop."""

    def __init__(self, on_interrupt: Callable[[], None]) -> None:
        import signal

        self.on_interrupt = on_interrupt
        self.reader, self.writer = socket.socketpair()
        self.reader.setblocking(False)
        self.writer.setblocking(False)
        self._previous_fd = signal.set_wakeup_fd(self.writer.fileno(), warn_on_full_buffer=False)
        self._previous_handler = signal.signal(signal.SIGINT, lambda *_: None)  # no KeyboardInterrupt
        self.notifier = QSocketNotifier(self.reader.fileno(), QSocketNotifier.Type.Read)
        self.notifier.activated.connect(self._readable)

    def _readable(self) -> None:
        import signal

        try:
            data = self.reader.recv(64)
        except (BlockingIOError, InterruptedError):
            return
        if signal.SIGINT in data:
            self.on_interrupt()

    def close(self) -> None:
        import signal

        self.notifier.setEnabled(False)
        signal.set_wakeup_fd(self._previous_fd)
        signal.signal(signal.SIGINT, self._previous_handler)
        self.reader.close()
        self.writer.close()


def watch_interrupts(on_interrupt: Callable[[], None]) -> InterruptWatch:
    """See :class:`InterruptWatch`."""
    return InterruptWatch(on_interrupt)
