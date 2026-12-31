"""The window offscreen (QT_QPA_PLATFORM=offscreen): rail, per-org profiles,
navigation control, client events, Host pickers. No real client is started."""

from __future__ import annotations

import os
import threading

import pytest

pytestmark = pytest.mark.qt

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("PySide6.QtWebEngineWidgets")


class FakeAgent:
    url = "http://127.0.0.1:1"

    def __init__(self):
        self.shown = []
        self.started = []
        self.replies = []
        self.shutdowns = 0
        self.forced = []
        self._stop = threading.Event()

    def client_events(self):
        self._stop.wait(5)
        return iter(())

    def start_client(self, org, **opts):
        self.started.append(org)
        return {"launch_url": "http://127.0.0.1:9/?launch=L", "message": "", "origin": "http://127.0.0.1:9"}

    def client_shown(self, org, shown):
        self.shown.append((org, shown))

    def shutdown(self, force=False):
        self.shutdowns += 1
        self.forced.append(force)

    def host_reply(self, rid, result=None, error=None):
        self.replies.append((rid, result))

    def environments(self):
        return []

    def health(self):
        return {"ok": True, "version": "0.306"}

    def client_settings(self):
        return {"warm_clients": 3, "idle_minutes": 20, "warm_memory_mb": 1024}

    # the publisher policy (V3-D26)
    policy_state = None

    def policy(self):
        st = self.policy_state or {"managed_by": None, "recorded": False, "approvals": {}, "accepted": None}
        self.policy_state = st
        return dict(st)

    def set_managed_by(self, org):
        self.policy()
        self.policy_state.update(managed_by=org, recorded=True)
        self.policy_state["accepted"] = {"platform": "https://pkgs.example/simple"} if org else None
        return {"managed_by": org}

    def approve(self, url, name=""):
        self.policy()
        self.policy_state["approvals"] = {**self.policy_state["approvals"], url.lower(): name or url}
        return {"approved": url}

    def revoke_approval(self, url):
        self.policy()
        self.policy_state["approvals"].pop(url, None)
        return {"revoked": True}

    def clients(self):
        return []


@pytest.fixture
def window(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from tgzr.edge.desktop_common.cli import DesktopOptions
    from tgzr.edge.desktop_qt import window as window_module
    from tgzr.edge.desktop_qt.window import MainWindow
    from tgzr.edge.home_manager import Home, OrgUnreachable

    def unreachable(url, timeout=5.0):
        raise OrgUnreachable(f"{url}: no network in the tests")

    monkeypatch.setattr(window_module, "fetch_org_info", unreachable)

    app = QApplication.instance() or QApplication([])
    home = Home.create(tmp_path / "home")
    home.add_org("https://a.example", "Alpha")
    home.add_org("https://b.example", "Beta")
    agent = FakeAgent()
    w = MainWindow(DesktopOptions(home=tmp_path / "home"), agent)
    yield w, agent, app
    agent._stop.set()
    w.events.stop()
    w.events.wait(6000)
    w._quitting = True  # really close (the close button only hides)
    w.close()


def _process(app, cond, tries=200):
    import time

    for _ in range(tries):
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_two_orgs_in_the_rail_with_separate_profiles(window):
    w, agent, app = window
    assert list(w.buttons) == ["https://a.example", "https://b.example"]
    assert _process(app, lambda: agent.started == ["https://a.example"])
    w.select("https://b.example")
    assert _process(app, lambda: agent.started[-1] == "https://b.example")
    pa, pb = w.profile("https://a.example"), w.profile("https://b.example")
    assert pa is not pb and pa.storageName() != pb.storageName()
    assert ("https://a.example", False) in agent.shown or _process(
        app, lambda: ("https://a.example", False) in agent.shown
    )


def test_views_only_load_their_own_client_origin(window):
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage

    w, agent, app = window
    view = w.view("https://a.example")
    view.page.client_origin = "http://127.0.0.1:9"
    opened = []
    view.page.open_link = opened.append
    nav = QWebEnginePage.NavigationType.NavigationTypeLinkClicked
    assert view.page.acceptNavigationRequest(QUrl("http://127.0.0.1:9/apps"), nav, True)
    assert not view.page.acceptNavigationRequest(QUrl("tgzr://b.example/x"), nav, True)
    assert opened == ["tgzr://b.example/x"]


def test_copy_buttons_reach_the_clipboard_on_the_client_origin_only(window):
    """Qt WebEngine asks for the clipboard permission; unanswered, nothing was copied
    (the entity browser's Copy ID did nothing in the desktop). OrgPage grants it to its own
    client's origin only. A shown, sized view: navigator.clipboard needs a focused page."""
    import http.server
    import socketserver

    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from tgzr.edge.desktop_qt.window import OrgPage

    page_html = b"<html><body><script>window.copy=t=>navigator.clipboard.writeText(t)</script></body></html>"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(page_html)

        def log_message(self, *args):
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    _w, _agent, app = window
    try:
        for client_origin, text, expected in ((origin, "own-origin", True), ("http://127.0.0.1:1", "other", False)):
            app.clipboard().setText("before")
            profile = QWebEngineProfile()  # off the record: no permission remembered from the first case
            view = QWebEngineView()
            page = OrgPage(profile, lambda _link: None, view)
            view.setPage(page)
            page.client_origin = origin  # the view may only load its client's origin
            view.resize(300, 200)
            view.show()
            loaded = []
            page.loadFinished.connect(loaded.append)
            page.load(QUrl(origin + "/"))
            assert _process(app, lambda loaded=loaded: bool(loaded))
            page.client_origin = client_origin  # the page asking is (or is not) the client's
            page.runJavaScript(f"copy({text!r})")
            if expected:
                assert _process(app, lambda text=text: app.clipboard().text() == text)
            else:
                _process(app, lambda: False, tries=50)
                assert app.clipboard().text() == "before"
            view.close()
            page.deleteLater()  # the page goes before its profile
            view.deleteLater()
            _process(app, lambda: False, tries=10)
            profile.deleteLater()
            _process(app, lambda: False, tries=5)
    finally:
        server.shutdown()


def test_client_events_update_badges_and_show_restart(window):
    w, agent, app = window
    view = w.view("https://a.example")
    view.loaded = True
    w.on_event(
        "clients",
        {"clients": [{"org": "https://a.example", "state": "crashed", "badge": 4, "message": "boom", "name": "Alpha"}]},
    )
    assert "4" in w.buttons["https://a.example"].text()
    assert not view.loaded and "boom" in view.status.text() and not view.restart.isHidden()


def test_an_org_never_opened_here_signs_in_then_opens(window):
    """The browser sign-in, asked again while the first one waits; then an org that wants
    an invitation; then the invitation came."""
    from tgzr.edge.agent import AgentError

    w, agent, app = window
    org = "https://b.example"
    waits, state = [], {"answer": "not_signed_in"}
    start = agent.start_client

    def start_client(o, **opts):
        if o == org and state["answer"]:
            code = state["answer"]
            raise AgentError(code, 502, {"error": code, "code": code, "detail": "bob@x.example is not a member"})
        return start(o, **opts)

    def sign_in(o):
        gate, error = threading.Event(), []
        waits.append((gate, error))
        gate.wait(10)
        if error:
            raise error[0]

    agent.start_client, agent.sign_in = start_client, sign_in
    w.select(org, "/apps/notes")
    view = w.view(org)
    assert _process(app, lambda: len(waits) == 1)
    assert "Sign in to Beta in your browser" in view.status.text()
    assert not view.restart.isHidden() and view.restart.text() == "Open the browser again"

    w.select(org)  # its rail button again: the browser is not opened a second time
    _process(app, lambda: False, tries=10)
    assert len(waits) == 1

    view.restart.click()
    assert _process(app, lambda: len(waits) == 2)
    waits[0][1].append(AgentError("cancelled by a newer sign-in", 409, {"cancelled": True}))
    waits[0][0].set()  # the older one ends: ignored
    _process(app, lambda: False, tries=10)
    assert "Sign in to Beta in your browser" in view.status.text()

    state["answer"] = "membership_required"
    waits[1][0].set()
    assert _process(app, lambda: "need an invitation to open Beta" in view.status.text())
    assert "bob@x.example is not a member" in view.status.text() and view.restart.text() == "Try again"

    state["answer"] = ""
    view.restart.click()
    assert _process(app, lambda: view.loaded)
    assert len(waits) == 2 and view.path == "/apps/notes"


def test_removing_an_org_that_waits_for_its_sign_in(window):
    from tgzr.edge.agent import AgentError

    w, agent, app = window
    gate, ended = threading.Event(), []

    def start_client(o, **opts):
        raise AgentError("not signed in", 401, {"code": "not_signed_in"})

    def sign_in(o):
        gate.wait(10)
        ended.append(o)

    agent.start_client, agent.sign_in = start_client, sign_in
    w.select("https://b.example")
    view = w.view("https://b.example")
    assert _process(app, lambda: view.signing_in)
    w.remove_rail("https://b.example")
    gate.set()
    assert _process(app, lambda: ended == ["https://b.example"])
    _process(app, lambda: False, tries=10)
    assert view.signing_in  # untouched since


def test_a_failed_sign_in_can_be_tried_again(window):
    from tgzr.edge.agent import AgentError

    w, agent, app = window
    asked = []

    def start_client(o, **opts):
        raise AgentError("not signed in", 401, {"code": "not_signed_in"})

    def sign_in(o):
        asked.append(o)
        if len(asked) == 1:
            raise AgentError("the browser never came back", 400)

    agent.start_client, agent.sign_in = start_client, sign_in
    w.select("https://b.example")
    view = w.view("https://b.example")
    assert _process(app, lambda: "never came back" in view.status.text())
    assert view.restart.text() == "Sign in"
    view.restart.click()  # signed in, yet still refused: said, not asked in a loop
    assert _process(app, lambda: "could not start" in view.status.text())
    assert len(asked) == 2 and view.restart.text() == "Restart"


def test_host_pick_folder_answers_the_agent(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    w, agent, app = window
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: "C:/work"))
    w.on_event("host", {"id": "r1", "org": "https://a.example", "op": "pick_folder", "args": {}})
    assert _process(app, lambda: agent.replies == [("r1", "C:/work")])
    w.on_event("host", {"id": "r2", "org": "https://a.example", "op": "set_title", "args": {"title": "SH010"}})
    assert w.windowTitle() == "TGZR — SH010"


@pytest.mark.parametrize(("button", "approved"), [("Approve", True), ("Cancel", False), (None, False)])
def test_the_desktop_asks_to_approve_the_indexes_an_update_waits_for(window, button, approved):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    w, agent, app = window
    seen: list[QMessageBox] = []

    def answer() -> None:
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            QTimer.singleShot(50, answer)
            return
        seen.append(box)
        assert "Alpha" in box.text() and "https://pi.example/own/beta" in box.text()
        assert box.textFormat() == Qt.TextFormat.PlainText  # the org's addresses are never read as HTML
        assert box.defaultButton().text().replace("&", "") == "Cancel"
        if button is None:
            box.reject()  # closed, or Escape
        else:
            next(b for b in box.buttons() if b.text().replace("&", "") == button).click()

    QTimer.singleShot(50, answer)
    indexes = [{"name": "own", "url": "https://pi.example/own/beta"}]
    w.on_event("host", {"id": "r1", "org": "https://a.example", "op": "approve_indexes", "args": {"indexes": indexes}})
    assert _process(app, lambda: agent.replies == [("r1", approved)]) and seen


def test_a_download_asks_where_to_save_it(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    w, _agent, _app = window

    class Download:
        def __init__(self) -> None:
            self.done: list = []

        def downloadFileName(self) -> str:  # noqa: N802 - Qt's name
            return "a.png"

        def setDownloadDirectory(self, d: str) -> None:  # noqa: N802
            self.done.append(("dir", d))

        def setDownloadFileName(self, n: str) -> None:  # noqa: N802
            self.done.append(("name", n))

        def accept(self) -> None:
            self.done.append("accept")

        def cancel(self) -> None:
            self.done.append("cancel")

    asked: list = []
    answer = {"path": "/tmp/out/b.png"}
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (asked.append(a[2]) or answer["path"], ""))
    )
    d = Download()
    w.download_requested(d)
    assert asked[0].endswith("a.png")
    assert d.done == [("dir", "/tmp/out"), ("name", "b.png"), "accept"]
    answer["path"] = ""  # the dialog was cancelled
    d = Download()
    w.download_requested(d)
    assert d.done == ["cancel"]


def test_deep_link_selects_org_and_path(window):
    w, agent, app = window
    w.open_link("tgzr://b.example/context/e1")
    assert w.current == "https://b.example"


def test_a_new_window_link_pops_the_org_out_at_its_path(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    loads = []
    monkeypatch.setattr(window_module.OrgView, "load", lambda self, url, path="/": loads.append((self.org, url, path)))
    w, agent, app = window
    w.open_link("tgzr://a.example")
    w.open_link("tgzr://b.example/tasks/mine?window=new")
    [popout] = w.popouts
    assert w.current == "https://a.example" and "https://b.example" in w.buttons
    assert popout.centralWidget().org == "https://b.example"
    assert _process(app, lambda: ("https://b.example", "http://127.0.0.1:9/?launch=L", "/tasks/mine") in loads)


def test_a_link_keeps_the_scheme_of_a_home_org_not_in_the_rail(window):
    w, agent, app = window
    w.home.add_org("http://dev.local:8000")
    w.open_link("tgzr://dev.local:8000")
    assert w.current == "http://dev.local:8000"


def test_window_and_tray_use_the_tgzr_icon(window):
    from tgzr.edge.desktop_common.icons import ICON_PATH

    w, _agent, _app = window
    assert ICON_PATH.is_file()
    assert not w.windowIcon().isNull()
    assert not w.tray.icon().isNull()


def test_tray_click_hides_then_shows_and_raises(window, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon

    w, _agent, _app = window
    monkeypatch.setattr(w, "in_front", lambda: True)
    w.show()
    assert w.isVisible()
    w.on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert not w.isVisible()
    w.on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert w.isVisible()
    # a minimized window is shown again (not hidden) by the next click
    w.showMinimized()
    w.on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert w.isVisible() and not w.isMinimized()
    # other clicks (double click, middle click) do nothing
    w.on_tray_activated(QSystemTrayIcon.ActivationReason.MiddleClick)
    assert w.isVisible()


def test_tray_menu_label_follows_the_window_and_a_link_reveals_a_hidden_window(window):
    w, _agent, _app = window
    w.show()
    w.update_toggle_action()
    assert w.toggle_action.text() == "Hide TGZR"
    w.hide()
    w.update_toggle_action()
    assert w.toggle_action.text() == "Show TGZR"
    w.open_link("tgzr://b.example/context/e1")
    assert w.isVisible()


def test_the_restart_button_restarts_the_org_it_belongs_to(window):
    # Qt's clicked passes a 'checked' bool: it must not replace the org's URL.
    w, agent, _app = window
    w.select("https://a.example", "/")
    view = w.views["https://a.example"]
    view.set_status("stopped", restart=True)
    agent.started.clear()
    view.restart.click()
    assert agent.started == ["https://a.example"]


def test_the_publishers_tab_shows_and_sets_the_managing_org_and_approvals(window):
    w, agent, app = window
    manage = w.manage
    manage._fill_policy(agent.policy())
    assert manage.managing.currentData() is None  # several orgs, none chosen: unmanaged
    assert "none was chosen" in manage.policy_note.text()
    # Choose Alpha: its accepted publishers are listed.
    manage.managing.setCurrentIndex(manage.managing.findData("https://a.example"))
    agent.set_managed_by(manage.managing.currentData())
    manage._fill_policy(agent.policy())
    assert manage.managing.currentData() == "https://a.example"
    assert manage.policy_note.text().startswith("Managed by")
    assert manage.accepted.rowCount() == 1 and manage.accepted.item(0, 1).text() == "https://pkgs.example/simple"
    # Approvals are listed (and removable) for when the computer has no managing org.
    agent.approve("https://pi.example/simple")
    manage._fill_policy(agent.policy())
    assert manage.approvals.count() == 1 and manage.approvals.item(0).data(256) == "https://pi.example/simple"


def test_reload_mode_shows_in_the_titles(window):
    from tgzr.edge.desktop_qt.manage import RELOAD_NOTE, manage_title

    w, agent, app = window
    assert w.windowTitle() == "TGZR" and RELOAD_NOTE not in manage_title("0.306")
    w.opts.reload = True
    w.on_event("host", {"id": "r", "org": "https://a.example", "op": "set_title", "args": {"title": "SH010"}})
    assert w.windowTitle() == "TGZR — SH010 (reload mode)"
    w.on_event("host", {"id": "r", "org": "https://a.example", "op": "set_title", "args": {}})
    assert w.windowTitle() == "TGZR (reload mode)"
    w.pop_out("https://b.example")
    assert w.popouts[-1].windowTitle() == "TGZR — Beta (reload mode)"
    w.show_manage()
    assert _process(app, lambda: "agent 0.306" in w.manage.title.text() and RELOAD_NOTE in w.manage.title.text())


def test_dev_repo_shows_in_the_titles(window):
    w, agent, app = window
    w.opts.dev_repo = "/home/me/DEV/tgzr.core"
    w.on_event("host", {"id": "r", "org": "https://a.example", "op": "set_title", "args": {"title": "SH010"}})
    assert w.windowTitle() == "TGZR — SH010 (dev repo tgzr.core)"
    w.opts.reload = True
    w.on_event("host", {"id": "r", "org": "https://a.example", "op": "set_title", "args": {}})
    assert w.windowTitle() == "TGZR (dev repo tgzr.core, reload mode)"
    w.pop_out("https://b.example")
    assert w.popouts[-1].windowTitle() == "TGZR — Beta (dev repo tgzr.core, reload mode)"


def test_the_manage_title_shows_the_agent_version(window):
    w, agent, app = window
    w.show_manage()
    assert _process(app, lambda: "agent 0.306" in w.manage.title.text())
    agent.health = lambda: {"ok": True}  # a /health answer without a version
    w.show_manage()
    assert _process(app, lambda: "agent version unknown" in w.manage.title.text())


def test_the_close_button_hides_to_the_tray(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    monkeypatch.setattr(window_module, "tray_available", lambda: True)
    w, agent, app = window
    w.select("https://a.example", "/")
    w.show()
    agent.shown.clear()
    assert w.close() is False  # the close event was ignored
    assert not w.isVisible() and agent.shutdowns == 0
    assert w.events.isRunning()  # still connected to the agent
    assert _process(app, lambda: ("https://a.example", False) in agent.shown)
    w.on_tray_activated(QtWidgets.QSystemTrayIcon.ActivationReason.Trigger)
    assert w.isVisible()
    assert _process(app, lambda: ("https://a.example", True) in agent.shown)


def test_without_a_tray_the_close_button_closes(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    monkeypatch.setattr(window_module, "tray_available", lambda: False)
    w, agent, _app = window
    w.show()
    assert w.close() is True
    assert not w.isVisible() and agent.shutdowns == 0


def test_quit_closes_and_stops_the_agent(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    monkeypatch.setattr(window_module, "tray_available", lambda: True)
    quits = []
    monkeypatch.setattr(window_module.QApplication, "quit", staticmethod(lambda: quits.append(True)))
    w, agent, _app = window
    w.show()
    w.pop_out("https://b.example")
    [popout] = w.popouts
    w.quit()
    assert not w.isVisible() and not popout.isVisible()
    assert agent.shutdowns == 1 and quits == [True]


def test_quit_survives_a_failing_shutdown(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    monkeypatch.setattr(window_module.QApplication, "quit", staticmethod(lambda: None))
    w, agent, _app = window

    def gone():
        raise RuntimeError("the agent is gone")

    agent.shutdown = gone
    w.show()
    w.quit()
    assert not w.isVisible()


def test_the_tray_menu_toggles_the_org_rail_and_remembers_it(window, tmp_path):
    from tgzr.edge.desktop_common.cli import DesktopOptions, last_org
    from tgzr.edge.desktop_qt.window import MainWindow

    w, agent, _app = window
    home = tmp_path / "home"
    w.select("https://b.example", "/")
    w.update_toggle_action()
    assert w.rail.isHidden() and w.rail_action.text() == "Show the org rail"  # hidden by default
    w.toggle_rail()
    w.update_toggle_action()
    assert not w.rail.isHidden() and w.rail_action.text() == "Hide the org rail"
    w.select("https://a.example", "/")  # switching orgs keeps the setting
    assert last_org(home) == "https://a.example"
    again = MainWindow(DesktopOptions(home=home), agent)
    try:
        assert not again.rail.isHidden()
        again.toggle_rail()
        assert again.rail.isHidden()
    finally:
        again.events.stop()
        again.events.wait(6000)
        again._quitting = True
        again.close()
    single = MainWindow(DesktopOptions(home=home, single=True, org="https://a.example"), agent)
    try:
        assert single.rail.isHidden() and not single.rail_action.isVisible()
    finally:
        single.events.stop()
        single.events.wait(6000)
        single._quitting = True
        single.close()


def test_the_tray_menu_opens_each_org_and_manage(window):
    w, agent, _app = window
    w.select("https://a.example", "/")
    w.hide()
    w.update_toggle_action()
    assert [a.text() for a in w.tray_menu.actions() if a.text()] == [
        "Show TGZR",
        "Alpha",
        "Beta",
        "Manage…",
        "Show the org rail",
        "Quit",
    ]
    assert w.org_actions["https://a.example"].isChecked()
    assert not w.org_actions["https://b.example"].isChecked()
    w.org_actions["https://b.example"].trigger()  # like Beta's rail button, and the window comes up
    assert w.isVisible() and w.current == "https://b.example"
    assert w.buttons["https://b.example"].isChecked()
    assert w.stack.currentWidget() is w.views["https://b.example"]
    w.hide()
    w.update_toggle_action()
    w.manage_action.trigger()  # like the rail's ⚙
    assert w.isVisible() and w.stack.currentWidget() is w.manage
    w.update_toggle_action()
    assert not any(a.isChecked() for a in w.org_actions.values())  # Manage is shown, no org
    w.add_rail("https://c.example")  # a new connection gets its item
    w.update_toggle_action()
    assert "https://c.example" in w.org_actions


def test_rail_and_tray_learn_the_org_name_from_its_info(window, tmp_path, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module
    from tgzr.edge.home_manager import Home, OrgInfo

    monkeypatch.setattr(window_module, "fetch_org_info", lambda url, timeout=5.0: OrgInfo(url, "Gamma", "0.307"))
    w, _agent, app = window
    w.add_rail("https://c.example")
    button = w.buttons["https://c.example"]
    assert _process(app, lambda: button.text().startswith("Gamma"))
    assert Home.create(tmp_path / "home").org("https://c.example").name == "Gamma"
    assert "Gamma" in button.toolTip()
    w.update_toggle_action()
    assert w.org_actions["https://c.example"].text() == "Gamma"
    button.set_badge(2, "running")  # the state mark and the badge follow the name
    assert button.text() == "Gamma ● 2"


def test_an_unknown_name_shows_the_host_and_long_names_are_elided(window, tmp_path):
    from tgzr.edge.home_manager import Home

    w, _agent, app = window
    w.add_rail("http://127.0.0.1:8081")  # unreachable in the tests: no name learned
    app.processEvents()
    assert w.buttons["http://127.0.0.1:8081"].text() == "127.0.0.1:8081"
    w.update_toggle_action()
    assert w.org_actions["http://127.0.0.1:8081"].text() == "127.0.0.1:8081"
    long = "The Very Long Name Of A Production Studio Org"
    Home.create(tmp_path / "home").add_org("https://a.example", long)
    button = w.buttons["https://a.example"]
    button.set_name(w.display_name("https://a.example"))
    button.set_badge(5, "running")
    assert button.text().endswith("… ● 5") and len(button.text()) < len(long)
    assert long in button.toolTip()
    w.update_toggle_action()
    assert w.org_actions["https://a.example"].text() == long


def test_an_empty_link_shows_and_raises_the_hidden_window(window):
    w, _agent, _app = window
    w.hide()
    w.open_link("")
    assert w.isVisible()
    assert w.statusBar().currentMessage() == ""  # not a bad link


class HandOverAgent:
    def __init__(self, attached=True):
        self.attached = attached
        self.links = []

    def desktop_open(self, link):
        self.links.append(link)
        return self.attached


def test_a_second_desktop_shows_the_running_one(tmp_path, capsys):
    from filelock import FileLock
    from tgzr.edge.desktop_common.cli import DesktopOptions
    from tgzr.edge.desktop_qt.window import run_window

    (tmp_path / "desktop").mkdir()
    held = FileLock(str(tmp_path / "desktop" / "desktop.lock"))
    with held:  # the running desktop (another thread: a FileLock is reentrant per thread)
        result = {}
        t = threading.Thread(target=lambda: result.update(code=run_window(DesktopOptions(home=tmp_path), agent)))
        agent = HandOverAgent()
        t.start()
        t.join(10)
        assert result == {"code": 0} and agent.links == [""]
        opts = DesktopOptions(home=tmp_path, org="https://a.example")
        t = threading.Thread(target=lambda: result.update(code=run_window(opts, agent)))
        t.start()
        t.join(10)
        assert agent.links == ["", "tgzr://a.example"]
    assert "already open" not in capsys.readouterr().err


def test_with_no_desktop_attached_the_second_one_says_so(tmp_path, capsys):
    from tgzr.edge.desktop_common.cli import DesktopOptions
    from tgzr.edge.desktop_common.one_desktop import hand_over

    agent = HandOverAgent(attached=False)
    assert hand_over(DesktopOptions(home=tmp_path), agent) == 0
    assert agent.links == [""]
    assert "the desktop is already open for this home" in capsys.readouterr().err


def test_run_window_tells_the_startup_hooks_once_the_window_is_shown(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from tgzr.edge.desktop_common import startup
    from tgzr.edge.desktop_common.cli import DesktopOptions
    from tgzr.edge.desktop_qt import window as window_module

    seen = []

    class Window:
        def __init__(self, opts, client):
            self.visible = False

        def show(self):
            self.visible = True

        def raise_(self):
            pass

        def interrupt(self):
            pass

    def on_shown():
        seen.append(win_holder[0].visible if win_holder else None)
        QApplication.quit()

    win_holder = []
    monkeypatch.setattr(window_module, "MainWindow", lambda o, c: win_holder.append(Window(o, c)) or win_holder[0])
    startup.when_shown(on_shown)
    assert window_module.run_window(DesktopOptions(home=tmp_path), object()) == 0
    assert seen == [True]
    startup.shown()  # once only
    assert seen == [True]


def test_a_directory_error_shows_a_dialog_over_add_an_org(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    w, _agent, _app = window
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: said.append(text))
    w.directory_failed("the org directory (https://d.example/v1/default-org) answered HTTP 503")
    assert w.stack.currentWidget() is w.manage
    assert len(said) == 1 and "answered HTTP 503" in said[0] and "Add an org" in said[0]


def test_the_rail_hides_itself_and_quits_after_asking(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    w, _agent, _app = window
    w.toggle_rail()  # shown (hidden by default)
    assert not w.rail.isHidden()
    w.rail_hide.click()
    assert w.rail.isHidden()  # the tray's "Show the org rail" brings it back
    w.update_toggle_action()
    assert w.rail_action.text() == "Show the org rail"

    quits: list[bool] = []
    monkeypatch.setattr(w, "quit", lambda: quits.append(True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    w.rail_quit.click()
    assert quits == []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.rail_quit.click()
    assert quits == [True]


class FakeFullScreenRequest:
    def __init__(self, on):
        self.on = on
        self.accepted = False

    def accept(self):
        self.accepted = True

    def toggleOn(self):  # noqa: N802
        return self.on


def test_a_page_going_fullscreen_hides_the_rail_and_escape_brings_it_back(window):
    from PySide6.QtWebEngineCore import QWebEngineSettings

    w, agent, app = window
    w.show()
    w.rail.setVisible(True)  # hidden by default: the tray shows it
    view = w.view("https://a.example")
    assert view.view.settings().testAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled)
    assert not view.exit_fullscreen.isEnabled()

    request = FakeFullScreenRequest(True)
    view.fullscreen_requested(request)
    assert request.accepted
    assert w.windowState() & w.windowState().WindowFullScreen
    assert not w.rail.isVisible() and view.exit_fullscreen.isEnabled()

    view.fullscreen_requested(FakeFullScreenRequest(False))  # what Escape leads to
    assert not (w.windowState() & w.windowState().WindowFullScreen)
    assert w.rail.isVisible() and not view.exit_fullscreen.isEnabled()


def test_a_popped_out_page_going_fullscreen_uses_its_own_window(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    monkeypatch.setattr(window_module.OrgView, "load", lambda self, url, path="/": None)
    w, agent, app = window
    w.pop_out("https://b.example")
    [popout] = w.popouts
    view = popout.centralWidget()
    view.fullscreen_requested(FakeFullScreenRequest(True))
    assert popout.windowState() & popout.windowState().WindowFullScreen
    assert not (w.windowState() & w.windowState().WindowFullScreen)
    view.fullscreen_requested(FakeFullScreenRequest(False))
    assert not (popout.windowState() & popout.windowState().WindowFullScreen)


def test_a_hidden_rail_stays_hidden_after_fullscreen(window):
    w, agent, app = window
    w.show()
    assert not w.rail.isVisible()
    view = w.view("https://a.example")
    view.fullscreen_requested(FakeFullScreenRequest(True))
    view.fullscreen_requested(FakeFullScreenRequest(False))
    assert not w.rail.isVisible()


def test_profile_paths_are_resolved_for_chromium(tmp_path):
    """A home given with ".." (--home ../dev-home): Chromium refuses such a cache path."""
    from PySide6.QtWidgets import QApplication
    from tgzr.edge.desktop_common.cli import DesktopOptions
    from tgzr.edge.desktop_qt.window import MainWindow
    from tgzr.edge.home_manager import Home

    app = QApplication.instance() or QApplication([])
    Home.create(tmp_path / "home")
    agent = FakeAgent()
    w = MainWindow(DesktopOptions(home=tmp_path / "sub" / ".." / "home"), agent)
    try:
        profile = w.profile("https://a.example")
        assert ".." not in profile.persistentStoragePath() and ".." not in profile.cachePath()
        assert profile.cachePath().startswith(str((tmp_path / "home").resolve()))
    finally:
        agent._stop.set()
        w.events.stop()
        w.events.wait(6000)
        w._quitting = True
        w.close()
        app.processEvents()


def test_tray_click_raises_a_window_behind_others_instead_of_hiding_it(window, monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon

    w, _agent, _app = window
    w.show()
    raised = []
    monkeypatch.setattr(w, "in_front", lambda: False)  # another app's window is in front
    monkeypatch.setattr(w, "activateWindow", lambda: raised.append(True))
    w.on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
    assert w.isVisible() and raised == [True]


def test_just_deactivated_by_the_tray_click_counts_as_in_front(window):
    import time

    w, _agent, _app = window
    w._deactivated_at = time.monotonic()
    assert w.in_front()
    w._deactivated_at = time.monotonic() - 5
    assert w.isActiveWindow() or not w.in_front()


@pytest.fixture
def quitting(window, monkeypatch):
    """Quit with a running agent: the process (pid 4242) exits when ``exited`` is set."""
    from tgzr.edge.desktop_common import closing as closing_module
    from tgzr.edge.desktop_qt import window as window_module

    exited = threading.Event()
    quits: list[bool] = []
    monkeypatch.setattr(window_module, "tray_available", lambda: True)
    monkeypatch.setattr(window_module, "agent_pid", lambda home: 4242)
    monkeypatch.setattr(closing_module, "pid_alive", lambda pid: not exited.is_set())
    monkeypatch.setattr(window_module.QApplication, "quit", staticmethod(lambda: quits.append(True)))
    w, agent, app = window
    w.show()
    yield w, agent, app, exited, quits
    exited.set()


def test_quit_waits_for_the_agent_and_shows_what_is_closing(quitting, capsys):
    w, agent, app, exited, quits = quitting
    w.quit()
    assert not w.isVisible() and agent.forced == [False]
    closing = w.closing
    assert closing is not None and closing.isVisible() and quits == []
    payload = {"orgs": [{"org": "https://a.example", "name": "Alpha", "state": "stopping"}], "done": False}
    w.events.received.emit("closing", payload)
    assert "Alpha: closing…" in closing.orgs.text()
    payload = {"orgs": [{"org": "https://a.example", "name": "Alpha", "state": "stopped"}], "done": True}
    w.events.received.emit("closing", payload)
    assert "Alpha: closed" in closing.orgs.text()
    assert quits == []  # the agent's process has not exited yet
    exited.set()
    assert _process(app, lambda: quits == [True])
    err = capsys.readouterr().err
    assert "tgzr: Alpha: closing…" in err and "tgzr: every org is closed" in err


def test_close_now_kills_the_clients_then_quits_without_waiting(quitting):
    w, agent, app, _exited, quits = quitting
    w.quit()
    w.closing.close_now.click()
    assert agent.forced == [False, True] and quits == []
    assert w.closing.close_now.text() == "Quit without waiting"
    w.closing.close_now.click()
    assert quits == [True] and agent.shutdowns == 2


def test_ctrl_c_kills_the_clients_and_a_second_one_quits_at_once(quitting):
    w, agent, _app, _exited, quits = quitting
    w.interrupt()
    assert agent.forced == [True] and w.closing.forced and quits == []
    w.interrupt()
    assert quits == [True] and agent.shutdowns == 1


def test_quit_without_a_running_agent_quits_at_once(window, monkeypatch):
    from tgzr.edge.desktop_qt import window as window_module

    quits: list[bool] = []
    monkeypatch.setattr(window_module, "agent_pid", lambda home: None)
    monkeypatch.setattr(window_module.QApplication, "quit", staticmethod(lambda: quits.append(True)))
    w, _agent, _app = window
    w.quit()
    assert quits == [True] and w.closing is None


def test_a_ctrl_c_wakes_the_event_loop(window):
    import signal

    from tgzr.edge.desktop_qt.closing import watch_interrupts

    _w, _agent, app = window
    seen: list[bool] = []
    previous = signal.getsignal(signal.SIGINT)
    watch = watch_interrupts(lambda: seen.append(True))
    try:
        signal.raise_signal(signal.SIGINT)
        assert _process(app, lambda: seen == [True])
    finally:
        watch.close()
    assert signal.getsignal(signal.SIGINT) is previous
