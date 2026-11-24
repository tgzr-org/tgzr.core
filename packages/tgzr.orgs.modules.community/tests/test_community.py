"""The community module asks members' clients for its NiceApps at the client's version."""

from __future__ import annotations

from packaging.requirements import Requirement
from tgzr.libs.package_management import Target
from tgzr.orgs.modules.community.contract import NICE_APPS
from tgzr.orgs.modules.community.server import edge_requirements
from tgzr.orgs.org.modules import EdgeInfo

LINUX = Target("3.12", "x86_64-unknown-linux-gnu")


def edge(client: str) -> EdgeInfo:
    return EdgeInfo(Requirement(client), LINUX, frozenset({"member"}))


def test_the_apps_follow_the_asking_clients_release():
    asked = edge_requirements(edge("tgzr.edge.nice_client==0.302"))
    assert asked == [f"{app}==0.302" for app in NICE_APPS]
    # A newer desktop gets the apps of its own release.
    assert edge_requirements(edge("tgzr.edge.nice_client==0.305")) == [f"{app}==0.305" for app in NICE_APPS]


def test_the_list_carries_no_version_of_its_own():
    assert all(Requirement(app).specifier == Requirement("x").specifier for app in NICE_APPS)


def test_other_clients_get_nothing():
    assert edge_requirements(edge("tgzr.edge.home==1.2.0")) == []
