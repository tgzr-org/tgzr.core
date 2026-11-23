"""The Host service in each window mode (desktop.md, M5 acceptance: Host
calls work in desktop and browser modes, HostUnavailable in headless mode)."""

from __future__ import annotations

from pathlib import Path

import pytest
from nc_helpers import FakeAgent, client_runtime
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.host import Host, HostUnavailable


def host_for(**kw) -> tuple[Host, NiceApp]:
    app = NiceApp("h")
    ref = app.require(Host)
    client_runtime("https://org.test", None, plugins=[app], **kw)
    return ref.get(), app


def test_headless_raises_host_unavailable(caplog):
    host, _ = host_for(window="headless")
    assert host.kind == "headless"
    with caplog.at_level("INFO", logger="tgzr.edge.nice_client.host"):
        host.notify("Done", "render finished")
    assert "Done" in caplog.text
    for call in (
        lambda: host.pick_files(),
        host.pick_folder,
        lambda: host.open("https://x.test"),
        lambda: host.reveal(Path(".")),
    ):
        with pytest.raises(HostUnavailable, match="headless"):
            call()


def test_desktop_calls_go_through_the_agent():
    agent = FakeAgent()
    host, _ = host_for(window="none", desktop=True, agent=agent)
    assert host.kind == "desktop"
    host.notify("Done", "SH010", urgency="high")
    host.set_badge(3)
    host.open("tgzr://org.test/example/notes")
    assert host.pick_files(multiple=True, filters=["Images (*.png)"]) == [Path("C:/a.png"), Path("C:/b.png")]
    assert host.pick_folder() == Path("C:/work")
    host.set_title("Notes")
    ops = [(b["op"], b["args"]) for b in agent.ops("/clients/host")]
    assert ops[0] == ("notify", {"title": "Done", "body": "SH010", "urgency": "high"})
    assert ops[1] == ("set_badge", {"count": 3})
    assert ops[2] == ("open", {"target": "tgzr://org.test/example/notes"})
    assert ops[3][0] == "pick_files" and ops[3][1]["filters"] == ["Images (*.png)"]
    assert [o for o, _ in ops[4:]] == ["pick_folder", "set_title"]


def test_desktop_without_a_window_raises():
    host, _ = host_for(window="none", desktop=True, agent=FakeAgent(desktop=False))
    with pytest.raises(HostUnavailable, match="no desktop window"):
        host.notify("x")


def test_open_checks_the_target():
    host, _ = host_for(window="none", desktop=True, agent=FakeAgent())
    with pytest.raises(ValueError, match="http"):
        host.open("file:///etc/passwd")


def test_browser_host():
    host, _ = host_for(window="browser")
    assert host.kind == "browser"
    impl = host.impl  # type: ignore[attr-defined]
    js: list[str] = []
    impl.run_js = js.append
    host.set_title("Notes")
    host.set_badge(2)
    assert js[-1] == 'document.title = "(2) Notes"'
    host.notify("Hi", "there")
    assert "Notification" in js[-1] and '"Hi"' in js[-1]
    host.open("https://example.test/doc")
    assert js[-1] == "window.open(\"https://example.test/doc\", '_blank')"
    with pytest.raises(HostUnavailable, match="browser cannot give file paths"):
        host.pick_files()
    impl.ask_path = lambda kind: "C:/x.exr"
    assert host.pick_files() == [Path("C:/x.exr")]
