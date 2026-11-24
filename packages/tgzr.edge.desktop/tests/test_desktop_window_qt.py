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
        self._stop = threading.Event()

    def client_events(self):
        self._stop.wait(5)
        return iter(())

    def start_client(self, org, **opts):
        self.started.append(org)
        return {"launch_url": "http://127.0.0.1:9/?launch=L", "message": "", "origin": "http://127.0.0.1:9"}

    def client_shown(self, org, shown):
        self.shown.append((org, shown))

    def host_reply(self, rid, result=None, error=None):
        self.replies.append((rid, result))

    def environments(self):
        return []

    def client_settings(self):
        return {"warm_clients": 3, "idle_minutes": 20, "warm_memory_mb": 1024}

    def clients(self):
        return []


@pytest.fixture
def window(tmp_path):
    from PySide6.QtWidgets import QApplication
    from tgzr.edge.desktop.cli import DesktopOptions
    from tgzr.edge.desktop.window import MainWindow
    from tgzr.edge.home_manager import Home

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


def test_host_pick_folder_answers_the_agent(window, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    w, agent, app = window
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: "C:/work"))
    w.on_event("host", {"id": "r1", "org": "https://a.example", "op": "pick_folder", "args": {}})
    assert _process(app, lambda: agent.replies == [("r1", "C:/work")])
    w.on_event("host", {"id": "r2", "org": "https://a.example", "op": "set_title", "args": {"title": "SH010"}})
    assert w.windowTitle() == "TGZR — SH010"


def test_deep_link_selects_org_and_path(window):
    w, agent, app = window
    w.open_link("tgzr://b.example/context/e1?run=blender")
    assert w.current == "https://b.example"


def test_window_and_tray_use_the_tgzr_icon(window):
    from tgzr.edge.desktop.window import ICON_PATH

    w, _agent, _app = window
    assert ICON_PATH.is_file()
    assert not w.windowIcon().isNull()
    assert not w.tray.icon().isNull()


def test_tray_click_hides_then_shows_and_raises(window):
    from PySide6.QtWidgets import QSystemTrayIcon

    w, _agent, _app = window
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
