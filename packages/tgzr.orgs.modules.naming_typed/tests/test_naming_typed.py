"""The typed scheme's org module (V3-D64): contributed to naming.schemes, its client package
on members' clients."""

from __future__ import annotations

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from packaging.requirements import Requirement
from tgzr.libs.package_management.resolve import Target
from tgzr.orgs.modules.naming.server import module as naming_module
from tgzr.orgs.modules.naming_typed.server import edge_requirements
from tgzr.orgs.modules.naming_typed.server import module as typed_module
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import EdgeInfo

A = system_principal("test")


@pytest.fixture
def first_party_modules():
    return [naming_module, typed_module]


def test_typed_is_installed_and_can_be_chosen(org):
    org.seed_access()
    org.catch_up()
    assert [r.name for r in org.queries.run(A, "naming", "schemes", {})] == ["default", "typed"]
    org.commands.execute(
        A, "settings.Value", "set", {"entity_id": None, "key": "naming.scheme", "values": {"scheme": "typed"}}
    )


def test_its_client_package_goes_to_members_clients():
    target = Target("3.12", "x86_64-manylinux_2_28")
    edge = EdgeInfo(client=Requirement("tgzr.edge.nice_client==0.335"), target=target)
    assert edge_requirements(edge) == ["tgzr.edge.naming.typed==0.335"]
    assert edge_requirements(EdgeInfo(client=Requirement("other==1"), target=target)) == []
