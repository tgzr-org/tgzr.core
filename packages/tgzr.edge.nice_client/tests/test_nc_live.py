"""The client's live channel and terms helpers (V3-D77, V3-D78, client API 3.6)."""

from __future__ import annotations

import asyncio
import queue
import time
from types import SimpleNamespace

import pytest
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.live import PRESENCE_KEY, LiveClient, LiveHandler


class FakeStream:
    def __init__(self, keys):
        self.keys = keys
        self.q: queue.Queue = queue.Queue()
        self.connected = True
        self.closed = False

    def __iter__(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self):
        self.closed = True
        self.q.put(None)


class FakeSession:
    def __init__(self):
        self.streams: list[FakeStream] = []
        self.published: list[tuple] = []
        self.modes: list[tuple] = []

    def live_stream(self, keys):
        s = FakeStream(keys)
        self.streams.append(s)
        return s

    def live_publish(self, topic, obj, data=None):
        self.published.append((topic, obj, data))

    def live_presence(self):
        return {"m1": "online"}

    def live_set_presence(self, mode, until=None):
        self.modes.append((mode, until))


def wait(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cond()


def test_on_live_registers_a_handler_and_refuses_bad_topics():
    app = NiceApp("x")

    @app.on_live("talky.typing")
    def typing(signal):
        pass

    assert app.live_handlers == [LiveHandler("talky.typing", typing)]
    with pytest.raises(ValueError, match="on_live"):
        app.on_live("talky.typing@entity:1")


def test_watch_reconnects_with_the_new_keys_and_dispatches():
    session = FakeSession()
    got = []
    handlers = [LiveHandler("talky.typing", got.append), LiveHandler("org.presence", lambda s: None)]
    live = LiveClient(session, handlers=lambda: handlers)
    live.start()
    wait(lambda: len(session.streams) == 1)
    assert session.streams[0].keys == [PRESENCE_KEY]  # presence followed by an app: watched at once
    wait(lambda: live.online == {"m1"})

    live.watch("talky.typing", "entity:1")
    wait(lambda: len(session.streams) == 2)
    assert session.streams[0].closed
    assert session.streams[1].keys == [PRESENCE_KEY, ("talky.typing", "entity:1")]
    session.streams[1].q.put({"topic": "talky.typing", "object": "entity:1", "sender": "m2", "data": {}})
    session.streams[1].q.put(
        {"topic": "org.presence", "object": "org:self", "sender": "m3", "data": {"state": "online"}}
    )
    wait(lambda: got and "m3" in live.online)
    assert got[0]["sender"] == "m2"

    live.watch("talky.typing", "entity:1")  # counted: no reconnect
    live.unwatch("talky.typing", "entity:1")
    time.sleep(0.05)
    assert len(session.streams) == 2
    live.unwatch("talky.typing", "entity:1")
    wait(lambda: len(session.streams) == 3)
    assert session.streams[2].keys == [PRESENCE_KEY]
    live.stop()
    assert session.streams[2].closed


def _refusal(*keys):
    from tgzr.orgs.contract import Problem, ProblemCode, ProblemError

    named = ", ".join(f"{t}@{o}" for t, o in keys)
    return ProblemError(Problem.of(ProblemCode.PERMISSION_DENIED, "no", permission="live", object=named))


def test_a_refused_topic_is_dropped_and_the_others_followed():
    session = FakeSession()
    handlers = [LiveHandler("talky.typing", lambda s: None), LiveHandler("org.presence", lambda s: None)]
    live = LiveClient(session, handlers=lambda: handlers)
    live.start()
    wait(lambda: len(session.streams) == 1)
    live.watch("talky.typing", "entity:1")
    live.watch("talky.typing", "entity:2")
    wait(lambda: len(session.streams) == 3)
    forbidden = ("talky.typing", "entity:1")
    session.streams[-1].q.put(_refusal(forbidden))  # the org names the topic it refuses
    wait(lambda: len(session.streams) == 4)
    assert session.streams[3].keys == [PRESENCE_KEY, ("talky.typing", "entity:2")]
    assert live.refused == {forbidden} and live.error is None

    live.watch("talky.typing", "entity:1")  # watched again: asked for again
    wait(lambda: len(session.streams) == 5)
    assert session.streams[4].keys == [PRESENCE_KEY, *sorted([forbidden, ("talky.typing", "entity:2")])]
    assert live.refused == set()

    session.streams[4].q.put(_refusal(forbidden))
    wait(lambda: len(session.streams) == 6)
    live.stop()
    live.start()  # signed in again (maybe as someone else): every topic asked for again
    wait(lambda: len(session.streams) == 7)
    assert forbidden in session.streams[6].keys
    live.stop()


def test_revoked_access_connects_again(monkeypatch):
    from tgzr.edge.nice_client import live as live_module
    from tgzr.orgs.connect.session import AccessRevoked

    monkeypatch.setattr(live_module, "REVOKED_RETRY", 0.01)
    session = FakeSession()
    live = LiveClient(session, handlers=lambda: [LiveHandler("talky.typing", lambda s: None)])
    live.start()
    live.watch("talky.typing", "entity:1")
    wait(lambda: len(session.streams) == 1)
    session.streams[0].q.put(AccessRevoked("http://org", None))
    wait(lambda: len(session.streams) == 2)  # the org's answer then says which topic it refuses
    assert session.streams[1].keys == [("talky.typing", "entity:1")]
    live.stop()


def test_another_refusal_stops_the_channel():
    from tgzr.orgs.contract import Problem, ProblemCode, ProblemError

    session = FakeSession()
    live = LiveClient(session, handlers=lambda: [LiveHandler("talky.typing", lambda s: None)])
    live.start()
    live.watch("talky.typing", "entity:1")
    wait(lambda: len(session.streams) == 1)
    session.streams[0].q.put(ProblemError(Problem.of(ProblemCode.MEMBERSHIP_REQUIRED, "not a member")))
    wait(lambda: live.error is not None)
    time.sleep(0.05)
    assert len(session.streams) == 1
    live.stop()


def test_the_newest_restart_wins_whichever_thread_connects_first():
    """unwatch then watch at once: two restarts. When the older one's thread connects first, its
    stream (the old keys) must not stay, and the newest one must not close itself."""
    import threading

    gate = threading.Event()
    new_keys = [("talky.typing", "entity:2")]

    class SlowNewest(FakeSession):
        def live_stream(self, keys):
            if keys == new_keys:  # the newest restart's thread: it connects last
                gate.wait(2)
            else:  # the older one: after both restarts, before the newest
                time.sleep(0.05)
            return super().live_stream(keys)

    session = SlowNewest()
    live = LiveClient(session, handlers=lambda: [LiveHandler("talky.typing", lambda s: None)])
    live.start()
    live.watch("talky.typing", "entity:1")
    live.unwatch("talky.typing", "entity:1")
    live.watch("talky.typing", "entity:2")
    time.sleep(0.1)  # the older thread (entity:1) has connected by now
    gate.set()
    wait(lambda: any(s.keys == new_keys for s in session.streams))
    time.sleep(0.1)
    newest = next(s for s in session.streams if s.keys == new_keys)
    assert live._stream is newest and not newest.closed
    assert all(s.closed for s in session.streams if s is not newest)
    live.stop()


def test_nothing_to_follow_opens_no_stream():
    session = FakeSession()
    live = LiveClient(session, handlers=list)
    live.start()
    time.sleep(0.05)
    assert session.streams == []
    live.publish("talky.typing", "entity:1", {"typing": True})
    assert session.published == [("talky.typing", "entity:1", {"typing": True})]


def test_a_failing_handler_does_not_stop_the_others():
    session = FakeSession()
    got = []

    def boom(signal):
        raise RuntimeError("boom")

    live = LiveClient(session, handlers=lambda: [LiveHandler("a.b", boom), LiveHandler("a.b", got.append)])
    live.start()
    live.watch("a.b", "o")
    wait(lambda: len(session.streams) == 1)
    session.streams[0].q.put({"topic": "a.b", "object": "o", "data": {}})
    wait(lambda: len(got) == 1)
    live.stop()


def test_show_right_panel_without_a_window_is_false():
    app = NiceApp("x")
    app.bind(SimpleNamespace(runtime=SimpleNamespace(view=lambda: None)))  # type: ignore[arg-type]
    assert app.show_right_panel() is False


def test_require_agreement_headless_raises(monkeypatch):
    from tgzr.edge.nice_client import terms
    from tgzr.orgs.contract.builtins.terms import TermsStatus

    async def fake_io(fn, *args):
        return fn(*args)

    monkeypatch.setattr("tgzr.edge.nice_client.runtime.io", fake_io)
    status = TermsStatus(name="uploaded_images", version=2, agreed_version=1, agreed=False)
    session = SimpleNamespace(query=lambda ref, params: status)
    context = SimpleNamespace(session=session, runtime=SimpleNamespace(window="headless"))
    with pytest.raises(terms.AgreementRequired, match="version 2"):
        asyncio.run(terms.require_agreement(context, "uploaded_images"))
    agreed = TermsStatus(name="uploaded_images", version=2, agreed_version=2, agreed=True)
    context.session = SimpleNamespace(query=lambda ref, params: agreed)
    assert asyncio.run(terms.require_agreement(context, "uploaded_images")) is True


def test_presence_modes_and_the_own_mode_set_again_on_each_connection():
    session = FakeSession()
    handlers = [LiveHandler("org.presence", lambda s: None)]
    live = LiveClient(session, handlers=lambda: handlers)
    soon = time.time() + 3600
    live.set_mode("focused", soon)
    assert session.modes == [("focused", soon)] and live.current_mode() == "focused"
    live.start()
    wait(lambda: len(session.streams) == 1)
    wait(lambda: session.modes == [("focused", soon), ("focused", soon)])  # the org may have restarted
    session.streams[0].q.put(
        {"topic": "org.presence", "object": "org:self", "sender": "m2", "data": {"state": "focused"}}
    )
    wait(lambda: live.presence == {"m1": "online", "m2": "focused"})
    assert live.online == {"m1", "m2"} and live.focused == {"m2"}
    session.streams[0].q.put(
        {"topic": "org.presence", "object": "org:self", "sender": "m2", "data": {"state": "offline"}}
    )
    wait(lambda: live.presence == {"m1": "online"})  # hidden looks offline
    live.set_mode("online", soon)
    assert session.modes[-1] == ("online", None) and live.mode_until is None
    live.mode, live.mode_until = "hidden", time.time() - 1
    assert live.current_mode() == "online"  # its time is over
    live.stop()
