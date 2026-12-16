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
            yield item

    def close(self):
        self.closed = True
        self.q.put(None)


class FakeSession:
    def __init__(self):
        self.streams: list[FakeStream] = []
        self.published: list[tuple] = []

    def live_stream(self, keys):
        s = FakeStream(keys)
        self.streams.append(s)
        return s

    def live_publish(self, topic, obj, data=None):
        self.published.append((topic, obj, data))

    def live_presence(self):
        return ["m1"]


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
