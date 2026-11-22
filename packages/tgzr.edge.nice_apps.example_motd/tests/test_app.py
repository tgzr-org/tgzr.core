"""The MOTD app as the client loads it."""

from __future__ import annotations

from importlib.metadata import EntryPoint, entry_points

from tgzr.edge.nice_apps.example_motd import app
from tgzr.edge.nice_apps.example_motd.service import MESSAGES, MotdService, PoolMotd
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins
from tgzr.edge.nice_client.services import ServicePriority

EP = EntryPoint("example_motd", "tgzr.edge.nice_apps.example_motd:MotdPlugin", ENTRY_POINT_GROUP)


def test_the_entry_point_is_declared():
    declared = [ep.value for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == "example_motd"]
    assert declared == ["tgzr.edge.nice_apps.example_motd:MotdPlugin"]


def test_it_provides_the_default_implementation():
    [provision] = app.provisions
    assert (provision.contract, provision.implementation, provision.priority) == (
        MotdService,
        PoolMotd,
        ServicePriority.DEFAULT,
    )
    assert app.pages == {} and app.widgets == {}  # a service-only app


def test_the_client_binds_it():
    manager = NiceAppManager(load_plugins([EP]))
    manager.setup(home=None, org_url="https://org.test")
    assert manager.report.refused == []
    service = manager.service(MotdService)
    assert isinstance(service, PoolMotd) and service.app is app
    assert {service.message() for _ in range(50)} <= set(MESSAGES)
