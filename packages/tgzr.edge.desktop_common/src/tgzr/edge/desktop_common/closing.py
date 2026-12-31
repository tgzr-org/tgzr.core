"""Quitting TGZR (desktop.md "Closing and quitting"): what the "Closing TGZR" window says.

The tray's Quit asks the agent to stop (``POST /shutdown``): it stops every org client at
the same time, then itself. The desktop process stays until the agent's process has
exited, so a TGZR started next finds nothing left to wait for. Meanwhile :class:`Closing`
lists the orgs still closing (the agent's ``closing`` events), for the window that shows it,
and prints the same to the terminal, if any. **Close now** (or a Ctrl-C in the terminal)
kills the org clients instead: their apps' shutdown handlers do not run. Runs
(``POST /spawn``) are left alone.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from typing import Any

from tgzr.edge.home_manager import pid_alive

__all__ = ["Closing", "agent_pid", "say", "wait_exit"]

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


def wait_exit(pid: int, stop: threading.Event, interval: float = 0.1) -> bool:
    """Wait until process ``pid`` has exited (True), or ``stop`` is set (False)."""
    while pid_alive(pid):
        if stop.wait(interval):
            return False
    return True


class Closing:
    """What TGZR still waits for while it quits: ``title``, ``lines``, ``button`` and its
    ``hint``, for the "Closing TGZR" window. ``changed`` is called after each change,
    ``finish`` when nothing is left to wait for."""

    def __init__(
        self, client: Any, changed: Callable[[], None], finish: Callable[[], None], *, forced: bool = False
    ) -> None:
        self.client = client
        self.changed = changed
        self.finish = finish
        self.forced = False
        self.states: dict[str, str] = {}  # org -> stopping | stopped
        self.names: dict[str, str] = {}
        self.title = "Closing TGZR…"
        self.lines = ["Stopping the org clients…"]
        self.button = "Close now"
        self.hint = "Kill the org clients without letting them finish (unsaved changes may be lost)"
        if forced:
            self._mark_forced()
            say("closing TGZR: killing the org clients (runs are left alone; Ctrl-C again: quit now)")
        else:
            say("closing TGZR: waiting for the org clients to stop (Ctrl-C kills them)")

    def on_event(self, name: str, payload: dict[str, Any]) -> None:
        if name != "closing":
            return
        for row in payload.get("orgs") or []:
            org, state = str(row.get("org")), str(row.get("state"))
            self.names[org] = str(row.get("name") or org)
            if self.states.get(org) != state:
                self.states[org] = state
                say(f"{self.names[org]}: {_STATES.get(state, state)}")
        self.lines = [f"{self.names[o]}: {_STATES.get(s, s)}" for o, s in self.states.items()]
        self.lines = self.lines or ["No org client was running."]
        if payload.get("done"):
            self.title = "Every org is closed: TGZR stops…"
            say("every org is closed")
        self.changed()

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
        self.changed()

    def _mark_forced(self) -> None:
        self.forced = True
        self.button = "Quit without waiting"
        self.hint = "Quit the desktop now; the agent ends by itself"
