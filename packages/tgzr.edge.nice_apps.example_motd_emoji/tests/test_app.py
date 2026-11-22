"""The emoji MOTD app as the client loads it, with the base MOTD app."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

from tgzr.edge.nice_apps.example_motd.service import MotdService
from tgzr.edge.nice_apps.example_motd_emoji import MESSAGES, EmojiMotd
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("example_motd_emoji", "tgzr.edge.nice_apps.example_motd_emoji:MotdEmojiPlugin", ENTRY_POINT_GROUP)
BASE = EntryPoint("example_motd", "tgzr.edge.nice_apps.example_motd:MotdPlugin", ENTRY_POINT_GROUP)


def setup(*eps: EntryPoint) -> NiceAppManager:
    manager = NiceAppManager(load_plugins(eps))
    manager.setup(home=None, org_url="https://org.test")
    assert manager.report.refused == []
    return manager


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "example_motd_emoji"]
    assert declared == ["tgzr.edge.nice_apps.example_motd_emoji:MotdEmojiPlugin"]


def test_messages_are_emojis_only():
    for message in MESSAGES:
        assert all(not c.isascii() or c == " " for c in message), message


def test_it_replaces_the_default_whatever_the_load_order():
    for eps in ((BASE, EP), (EP, BASE)):
        service = setup(*eps).service(MotdService)
        assert isinstance(service, EmojiMotd)
        assert {service.message() for _ in range(50)} <= set(MESSAGES)


def test_it_works_without_the_base_app_loaded():
    # The contract's package is installed (a dependency); its app need not be.
    assert isinstance(setup(EP).service(MotdService), EmojiMotd)
