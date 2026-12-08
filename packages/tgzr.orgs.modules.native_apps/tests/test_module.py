"""The native_apps module: its settings key cascades down the tree, and every member's client
gets Native Apps (V3-D61)."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.native_apps.server
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from tgzr.orgs.modules.native_apps import contract
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import EdgeInfo

A = system_principal("test")
KEY = contract.settings.name


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.native_apps.server.module]


def _set(org, entity_id, values):
    org.commands.execute(A, "settings.Value", "set", {"entity_id": entity_id, "key": KEY, "values": values})
    org.catch_up()


def test_the_settings_cascade_from_the_project_to_the_shot(org):
    org.seed_access()
    org.seed_entity_types()
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["project"]}
    )
    org.catch_up()
    px = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
    sh = org.commands.execute(
        A, "entities.Entity", "create", {"type": "shot", "code": "SH010", "parent_id": px}
    ).aggregate_id
    org.catch_up()
    _set(org, None, {"env": [{"op": "set", "name": "STUDIO", "value": "acme"}], "extensions": {".exr": "krita"}})
    _set(
        org,
        px,
        {"apps": {"blender": {"version": "5.3", "requirements": [{"op": "add", "requirement": "acme-blender>=1"}]}}},
    )
    _set(
        org,
        sh,
        {
            "apps": {
                "blender": {
                    "requirements": [{"op": "add", "requirement": "acme-fx"}],
                    "env": [{"op": "set", "name": "FX", "value": "1"}],
                }
            },
        },
    )
    raw = org.queries.run(A, "settings", "effective", {"entity_id": sh, "key": KEY}).values
    s = contract.NativeAppsSettings.model_validate(raw)
    blender = s.app("blender")
    assert blender.version == "5.3"
    assert blender.requirements.apply() == ["acme-blender>=1", "acme-fx"]
    assert blender.env.apply() == {"FX": "1"} and s.env.apply() == {"STUDIO": "acme"}
    assert s.extensions.root == {".exr": "krita"}
    assert s.app("krita") == contract.AppSettings()  # nothing set: empty


def test_every_member_s_client_gets_native_apps():
    from packaging.requirements import Requirement
    from tgzr.libs.package_management.resolve import Target
    from tgzr.orgs.modules.native_apps.server import edge_requirements

    target = Target("3.12", "x86_64-manylinux_2_28")
    client = EdgeInfo(client=Requirement("tgzr.edge.nice_client==0.334"), target=target)
    assert edge_requirements(client) == ["tgzr.edge.nice_apps.native_apps==0.334"]
    assert edge_requirements(EdgeInfo(client=Requirement("other==1"), target=target)) == []
