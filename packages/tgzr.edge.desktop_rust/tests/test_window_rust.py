"""The Rust window's Python side: what it tells the program, and what it makes of its events."""

from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path

import desktop_fakes as fakes
import pytest
from desktop_fakes import A, B
from tgzr.edge.desktop_common.desktop import MAIN
from tgzr.edge.desktop_rust import program, window
from tgzr.edge.desktop_rust.window import Loop, RustDisplay, file_filter, page_name

SENT: list[dict] = []  # what the program was told


@pytest.fixture
def shown(tmp_path):
    """A desktop in a RustDisplay whose program only records what it is told."""
    SENT.clear()
    desktop = fakes.make_desktop(tmp_path / "home")
    display = RustDisplay(Loop(), tmp_path / "home")
    desktop.display = display
    display.desktop = desktop
    display.send = SENT.append
    display.on_event({"event": "started", "tray": True})
    display.open_main(desktop.title_for())
    desktop.start()
    display.on_event({"event": "panel", "window": MAIN, "data": {"do": "ready"}})
    display.draw()
    return display


def did(_display, what):
    return [c for c in SENT if c["do"] == what]


def user(display, window=MAIN, **data):
    display.on_event({"event": "panel", "window": window, "data": data})
    display.draw()


def test_an_org_gets_its_own_page_profile_and_origin(shown, tmp_path):
    user(shown, do="select", org=B)
    a, b = did(shown, "page")
    assert a["page"].startswith("page-main-") and a["page"] != b["page"]
    assert a["origin"] == "http://127.0.0.1:9" and a["url"].startswith(a["origin"])
    assert a["profile"] != b["profile"] and Path(a["profile"]).parent == tmp_path / "home" / "desktop" / "profiles_rust"
    assert did(shown, "layout")[-1] == {"do": "layout", "window": MAIN, "panel": "none", "page": b["page"]}


def test_only_changes_are_sent(shown):
    before = len(SENT)
    shown.changed()
    shown.draw()
    assert len(SENT) == before
    user(shown, do="toggle_rail")
    assert {c["do"] for c in SENT[before:]} == {"layout", "draw", "tray"}


def test_the_program_never_gets_the_agents_address_or_secret(shown):
    shown.desktop.client.url = "http://127.0.0.1:54321"
    shown.desktop.client.token = "the-agents-secret"
    user(shown, do="manage")
    for tab in ("connections", "environments", "publishers", "settings"):
        user(shown, do="manage_action", action="tab", args={"tab": tab})
    assert "the-agents-secret" not in json.dumps(SENT)


def test_a_popped_out_org_is_another_page(shown):
    user(shown, do="pop_out", org=A)
    page = did(shown, "page")[-1]
    assert page["window"] == "popout-1" and page["profile"] == did(shown, "page")[0]["profile"]
    user(shown, window="popout-1", do="ready")
    shown.on_event({"event": "close", "window": "popout-1", "tray": True})
    assert did(shown, "forget")[-1]["page"] == page["page"] and did(shown, "close")[-1]["window"] == "popout-1"


def test_a_pop_outs_panel_only_restarts_its_own_org(shown):
    user(shown, do="pop_out", org=A)
    before = list(shown.desktop.client.started)
    for data in (
        {"do": "restart", "org": B},
        {"do": "manage_action", "action": "clean_up"},
        {"do": "select", "org": B},
    ):
        user(shown, window="popout-1", **data)
    assert shown.desktop.client.started == before and shown.desktop.current == A
    user(shown, window="popout-1", do="restart", org=A)
    assert shown.desktop.client.started == [*before, A]


def test_a_question_waits_for_its_answer(shown):
    answers = []
    for yes in (True, False):
        shown.ask("Approve?", "text", "detail", "Approve", answers.append)
        name = did(shown, "window")[-1]["window"]
        user(shown, window=name, do="ready")
        assert did(shown, "draw")[-1]["view"] == {
            "kind": "dialog",
            "text": "text",
            "detail": "detail",
            "yes": "Approve",
        }
        user(shown, window=name, do="answer", yes=yes)
        user(shown, window=name, do="answer", yes=True)  # a second click: already answered
    shown.ask("Approve?", "text", "detail", "Approve", answers.append)
    shown.on_event({"event": "close", "window": did(shown, "window")[-1]["window"], "tray": True})
    assert answers == [True, False, False]


def test_pickers(shown):
    picked = []
    shown.pick("files", "Choose", ["Images (*.png *.jpg)"], picked.append)
    shown.pick("folder", "Choose", [], picked.append)
    files, folder = did(shown, "pick")
    assert files["filters"] == [{"name": "Images (*.png *.jpg)", "patterns": ["*.png", "*.jpg"]}]
    shown.on_event({"event": "picked", "id": folder["id"], "paths": []})
    shown.on_event({"event": "picked", "id": files["id"], "paths": ["/a.png"]})
    assert picked == [None, ["/a.png"]]
    assert file_filter("*.png;*.jpg")["patterns"] == ["*.png", "*.jpg"] and file_filter("")["patterns"] == ["*"]


def test_closing_window_and_quit(shown, monkeypatch):
    shown.desktop.find_agent = lambda _home: 4242
    shown.on_event({"event": "tray", "item": "quit"})
    shown.draw()
    assert did(shown, "window")[-1]["window"] == "closing"
    user(shown, window="closing", do="ready")
    assert did(shown, "draw")[-1]["view"]["kind"] == "closing"
    user(shown, window="closing", do="close_now")
    assert shown.desktop.client.forced == [False, True]


def test_a_page_the_program_cannot_show_offers_a_restart(shown):
    shown.on_event({"event": "failed", "command": "page", "page": did(shown, "page")[0]["page"], "error": "no"})
    shown.draw()
    assert did(shown, "draw")[-1]["view"]["status"]["button"] == "Restart"
    assert did(shown, "layout")[-1]["page"] is None


def test_the_program_ending_by_itself_ends_the_desktop(shown):
    shown.on_event({"event": "ended", "code": 1})
    assert shown.loop.run() == 1 and shown.desktop.client.forced == []


def test_page_names_are_plain(shown):
    view = shown.desktop.views[(MAIN, A)]
    view.org = "http://127.0.0.1:8081"
    assert set(page_name(view)) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


def test_the_loop_runs_work_elsewhere_and_answers_in_its_own_thread():
    loop, seen = Loop(), []

    def answered(result, error):
        seen.append((result, str(error), threading.get_ident()))
        if len(seen) == 2:
            loop.end(3)

    loop.background(lambda: 1 / 0, answered)
    loop.background(threading.get_ident, answered)
    assert loop.run() == 3
    assert {s[2] for s in seen} == {threading.get_ident()}
    assert any("division" in s[1] for s in seen) and not any(s[0] == threading.get_ident() for s in seen)


# -- the program ------------------------------------------------------------------------------


def test_a_development_install_without_the_program_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setattr(program, "__file__", str(tmp_path / "program.py"))
    monkeypatch.delenv(program.ENV_PROGRAM, raising=False)
    with pytest.raises(program.CannotShow, match="README"):
        program.find_program()
    monkeypatch.setenv(program.ENV_PROGRAM, str(tmp_path / "gone"))
    with pytest.raises(program.CannotShow, match="names no file"):
        program.find_program()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux libraries")
def test_missing_libraries_are_named_with_the_command(monkeypatch, capsys, tmp_path):
    def load(name):
        if "webkit" in name:
            raise OSError(name)

    assert program.missing_libraries(load) == ["WebKitGTK 4.1"]
    monkeypatch.setattr(window, "missing_libraries", lambda: ["WebKitGTK 4.1"])
    monkeypatch.setattr(window, "run_one_desktop", lambda opts, client, show: show())
    told = []
    monkeypatch.setattr(window, "show_error", told.append)
    assert window.run_window(None, None) == 1  # type: ignore[arg-type]
    assert "sudo apt install libwebkit2gtk-4.1-0" in told[0]


def test_talking_to_the_program(tmp_path):
    fake = tmp_path / "fake"
    fake.write_text(
        f"#!{sys.executable}\nimport sys, json\nprint('a library says hello', flush=True)\n"
        "for line in sys.stdin:\n    print(json.dumps({'event': 'got', 'command': json.loads(line)}), flush=True)\n"
        "sys.exit(7)\n"
    )
    fake.chmod(0o755)
    if sys.platform == "win32":
        pytest.skip("a script is not a program there")
    events, ended = [], threading.Event()

    def on_event(e):
        events.append(e)
        if e["event"] == "ended":
            ended.set()

    p = program.Program(fake, on_event, downloads=tmp_path / "d")
    p.send({"do": "title", "title": "é"})
    p.close()
    assert ended.wait(5)
    assert [e.get("command", {}).get("do") for e in events] == ["start", "title", None]
    assert events[1]["command"]["title"] == "é" and events[-1]["code"] == 7
    p.send({"do": "late"})  # ended: nothing to tell, no error


def test_errors_are_said_on_the_terminal(monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setitem(sys.modules, "tkinter", None)  # no dialog in the tests
    if sys.platform != "win32":
        program.show_error("no web engine")
        assert "tgzr: no web engine" in err.getvalue()
