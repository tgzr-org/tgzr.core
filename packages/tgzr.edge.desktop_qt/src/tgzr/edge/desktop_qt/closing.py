"""Quitting TGZR (desktop.md "Closing and quitting"): the "Closing TGZR" window.

The tray's Quit asks the agent to stop (``POST /shutdown``): it stops every org client at
the same time, then itself. The desktop process stays until the agent's process has
exited, so a TGZR started next finds nothing left to wait for. Meanwhile this window lists
the orgs still closing (the agent's ``closing`` events) and prints the same to the
terminal, if any. **Close now** (or a Ctrl-C in the terminal) kills the org clients
instead: their apps' shutdown handlers do not run. Runs (``POST /spawn``) are left alone.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QSocketNotifier, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from tgzr.edge.desktop_common.closing import Closing, agent_pid, say, wait_exit

__all__ = ["ClosingWindow", "InterruptWatch", "agent_pid", "say", "watch_interrupts"]


class _Exited(QObject):
    exited = Signal()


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
        self._stop_wait = threading.Event()
        self.setWindowTitle("Closing TGZR")
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        self.closing = Closing(client, self.show_states, self.finish, forced=forced)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: bold")
        self.orgs = QLabel()
        self.orgs.setTextFormat(Qt.TextFormat.PlainText)
        self.close_now = QPushButton()
        self.close_now.clicked.connect(self.force)
        layout.addWidget(self.title)
        layout.addWidget(self.orgs)
        layout.addWidget(self.close_now)
        self.show_states()
        events.received.connect(self.on_event)
        self._exited = _Exited()
        self._exited.exited.connect(self.finish)
        threading.Thread(target=self._wait, args=(wait,), name="tgzr-wait-agent", daemon=True).start()

    def _wait(self, wait: Callable[[int, threading.Event], bool]) -> None:
        if wait(self.pid, self._stop_wait):
            self._exited.exited.emit()

    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        self.closing.on_event(name, payload)  # this widget's method: Qt then calls it in its thread

    @property
    def forced(self) -> bool:
        return self.closing.forced

    def show_states(self) -> None:
        self.title.setText(self.closing.title)
        self.orgs.setText("\n".join(self.closing.lines))
        self.close_now.setText(self.closing.button)
        self.close_now.setToolTip(self.closing.hint)

    def force(self) -> None:
        """Close now, or a Ctrl-C (tgzr.edge.desktop_common.closing)."""
        self.closing.force()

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
