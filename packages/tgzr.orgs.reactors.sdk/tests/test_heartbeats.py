"""A declared reactor's heartbeats (headless-and-farm.md "Running reactors")."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from tgzr.orgs.reactors.sdk.reactor import Reactor, _heartbeat_loop


class Beats:
    def __init__(self, fail_first: bool = False) -> None:
        self.calls: list[tuple[str, int, str]] = []
        self.fail_first = fail_first

    def reactor_heartbeat(self, name: str, position: int, version: str) -> None:
        self.calls.append((name, position, version))
        if self.fail_first and len(self.calls) == 1:
            raise ConnectionError("org restarting")


def test_heartbeats_report_the_position_and_survive_failures():
    reactor = Reactor("bridge")
    settings = SimpleNamespace(name="deadline-bridge", reactor_version="1.2.0", heartbeat_seconds=0.01)
    checkpoint = SimpleNamespace(position=41)
    session, done = Beats(fail_first=True), threading.Event()
    t = threading.Thread(target=_heartbeat_loop, args=(reactor, settings, session, checkpoint, done), daemon=True)
    t.start()
    while len(session.calls) < 3:
        pass
    done.set()
    t.join(2)
    assert not t.is_alive()
    assert session.calls[0] == ("deadline-bridge", 41, "1.2.0") and len(session.calls) >= 3
