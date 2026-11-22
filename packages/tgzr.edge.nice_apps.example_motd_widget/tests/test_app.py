"""The MOTD widget app as the client loads it, with NiceGUI's user simulation."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.example_motd.service import MESSAGES as POOL
from tgzr.edge.nice_apps.example_motd.service import MotdService
from tgzr.edge.nice_apps.example_motd_emoji import MESSAGES as EMOJIS
from tgzr.edge.nice_apps.example_motd_widget import app
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("example_motd_widget", "tgzr.edge.nice_apps.example_motd_widget:MotdWidgetPlugin", ENTRY_POINT_GROUP)
BASE = EntryPoint("example_motd", "tgzr.edge.nice_apps.example_motd:MotdPlugin", ENTRY_POINT_GROUP)
EMOJI = EntryPoint("example_motd_emoji", "tgzr.edge.nice_apps.example_motd_emoji:MotdEmojiPlugin", ENTRY_POINT_GROUP)
WIDGET = "widget:example_motd_widget:motd"


def setup(*eps: EntryPoint) -> NiceAppManager:
    manager = NiceAppManager(load_plugins(eps))
    manager.setup(home=None, org_url="https://org.test")
    return manager


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "example_motd_widget"]
    assert declared == ["tgzr.edge.nice_apps.example_motd_widget:MotdWidgetPlugin"]


def test_it_requires_the_service_and_only_has_a_widget():
    assert app.requirements == [MotdService] and app.provisions == []
    assert app.pages == {} and list(app.widgets) == ["motd"]


def test_refused_without_a_provider():
    manager = setup(EP)
    [refused] = manager.report.refused
    assert refused.entry_point.startswith("example_motd_widget")
    assert "MotdService: no app provides it" in refused.reason
    assert not manager.has_widget(WIDGET)


async def _click_the_tile(user: User, manager: NiceAppManager) -> str:
    assert manager.report.refused == []

    @ui.page("/")
    def page() -> None:
        with ui.element("div").classes("w-40 h-40"):
            manager.render_widget(WIDGET)

    await user.open("/")
    user.find(marker="motd-tile").trigger("click")
    await user.should_see(marker="motd-message")
    return user.find(marker="motd-message").elements.pop().text


async def test_the_dialog_shows_a_message_of_the_default_service(user: User):
    assert await _click_the_tile(user, setup(BASE, EP)) in POOL


async def test_the_dialog_shows_the_emoji_service_when_installed(user: User):
    assert await _click_the_tile(user, setup(EP, BASE, EMOJI)) in EMOJIS
