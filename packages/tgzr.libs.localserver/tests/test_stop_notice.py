"""Pages that stop reconnecting once their server has stopped (D66)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import nicegui
import pytest
import uvicorn
from nicegui import Client, core
from tgzr.libs.localserver import stop_notice
from tgzr.libs.localserver.stop_notice import NoticeServer, notify_stopped, stop_notice_head


@pytest.fixture
def emitted(monkeypatch):
    sent = []

    async def emit(event, data, room=None):
        if room == "broken":
            raise RuntimeError("socket gone")
        sent.append((event, data, room))

    monkeypatch.setattr(core, "sio", SimpleNamespace(emit=emit), raising=False)
    monkeypatch.setattr(stop_notice, "FLUSH_DELAY", 0)
    return sent


def _clients(monkeypatch, **connected):
    instances = {cid: SimpleNamespace(id=cid, has_socket_connection=on) for cid, on in connected.items()}
    monkeypatch.setattr(Client, "instances", instances)


def test_notify_tells_each_connected_page_only(monkeypatch, emitted):
    _clients(monkeypatch, a=True, b=False, c=True)
    assert asyncio.run(notify_stopped("It stopped </script>")) == 2
    assert [room for _, _, room in emitted] == ["a", "c"]
    event, data, _ = emitted[0]
    assert event == "run_javascript"
    assert set(data) == {"code"}  # no "_id": the page accepts it outside the outbox's order
    assert "window.tgzrStopped(" in data["code"] and "</script>" not in data["code"]


def test_notify_swallows_a_failing_page(monkeypatch, emitted):
    _clients(monkeypatch, broken=True, ok=True)
    assert asyncio.run(notify_stopped("stopped")) == 1
    assert [room for _, _, room in emitted] == ["ok"]


def test_notify_with_no_page(monkeypatch, emitted):
    _clients(monkeypatch)
    assert asyncio.run(notify_stopped("stopped")) == 0


def _server(monkeypatch, message):
    calls = []

    async def notify(msg):
        calls.append(("notify", msg))
        return 1

    async def base_shutdown(self, sockets=None):
        calls.append(("shutdown", sockets))

    monkeypatch.setattr(stop_notice, "notify_stopped", notify)
    monkeypatch.setattr(uvicorn.Server, "shutdown", base_shutdown)
    return NoticeServer(uvicorn.Config(app=None), stop_message=message), calls


def test_server_notifies_before_closing_the_connections(monkeypatch):
    server, calls = _server(monkeypatch, "bye")
    asyncio.run(server.shutdown(["s"]))
    assert calls == [("notify", "bye"), ("shutdown", ["s"])]


def test_server_without_message_does_not_notify(monkeypatch):
    server, calls = _server(monkeypatch, None)
    asyncio.run(server.shutdown())
    assert calls == [("shutdown", None)]


def test_server_shuts_down_even_if_notifying_fails(monkeypatch):
    server, calls = _server(monkeypatch, "bye")

    async def broken(msg):
        raise RuntimeError("boom")

    monkeypatch.setattr(stop_notice, "notify_stopped", broken)
    asyncio.run(server.shutdown())
    assert calls == [("shutdown", None)]


def test_head_script_gives_up_after_the_delay():
    head = stop_notice_head(give_up_after=60, lost_message="Lost </script> it")
    assert head.startswith("<script>") and head.endswith("</script>")
    assert "const giveUpAfter = 60.0;" in head
    assert head.count("</script>") == 1  # the message cannot close the element
    assert "window.tgzrStopped = " in head


def test_head_script_without_fallback():
    assert "const giveUpAfter = null;" in stop_notice_head(give_up_after=None)


def test_head_script_refuses_a_non_positive_delay():
    with pytest.raises(ValueError):
        stop_notice_head(give_up_after=0)


def test_nicegui_page_still_runs_javascript_messages_without_id():
    """The notice relies on NiceGUI's page protocol: guard it on upgrades."""
    js = (Path(nicegui.__file__).parent / "static" / "nicegui.js").read_text()
    assert "run_javascript: (msg) => runJavascript(msg.code, msg.request_id)" in js
    assert "args[0]._id !== undefined" in js
    assert 'window.socket.io.on("reconnect_attempt"' in js
