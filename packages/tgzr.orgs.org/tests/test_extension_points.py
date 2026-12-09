"""Module extension points and module object types (V3-D63)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from org_conftest import ISSUER, member_token
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import Module, ModuleDefinitionError
from tgzr.orgs.org.modules.loader import ModuleLoadError, build_registry

A = system_principal("test")


@dataclass(frozen=True)
class Kind:
    name: str


host = Module(
    namespace="host",
    version="1.0.0",
    publisher="platform",
    extension_points={"kinds": Kind},
    contributes={"host.kinds": [Kind("own")]},
    access_types={"thing": {"user": ["user", "service", "link", "userset"]}},
    permissions={"host:use": {"host:thing": "user"}},
)
extra = Module(
    namespace="extra",
    version="1.0.0",
    publisher="platform",
    requires=("host",),
    contributes={"host.kinds": [Kind("x")]},
)


def test_contributions_in_load_order(org_settings):
    reg = build_registry(org_settings, [extra, host])
    assert [k.name for k in reg.contributions["host.kinds"]] == ["own", "x"]


def test_a_contribution_needs_the_module_in_requires():
    with pytest.raises(ModuleDefinitionError, match="does not require 'host'"):
        Module(namespace="bad", version="1.0.0", publisher="platform", contributes={"host.kinds": [Kind("x")]})


def test_unknown_point_and_wrong_item_are_refused(org_settings):
    unknown = Module(
        namespace="unknown", version="1.0.0", publisher="platform", requires=("host",), contributes={"host.nope": [1]}
    )
    with pytest.raises(ModuleLoadError, match="no such extension point"):
        build_registry(org_settings, [host, unknown])
    wrong = Module(
        namespace="wrong", version="1.0.0", publisher="platform", requires=("host",), contributes={"host.kinds": ["x"]}
    )
    with pytest.raises(ModuleLoadError, match="which takes"):
        build_registry(org_settings, [host, wrong])


def test_access_types_are_checked():
    with pytest.raises(ModuleDefinitionError, match="subject kinds"):
        Module(namespace="mod", version="1.0.0", publisher="platform", access_types={"t": {"user": ["robot"]}})
    with pytest.raises(ModuleDefinitionError, match="no relation"):
        Module(namespace="mod", version="1.0.0", publisher="platform", access_types={"t": {}})


@pytest.fixture
def first_party_modules():
    return [host, extra]


def test_module_object_types_are_granted_per_object(org, issuer):
    org.seed_access()
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    assert "host:thing" in org.access_model.types
    assert not org.decide(ben, "host:use", "host:thing:42").allowed
    org.commands.execute(
        A, "access.Tuple", "grant", {"object": "host:thing:42", "relation": "user", "subject": f"user:{ISSUER}|ben"}
    )
    org.catch_up()
    assert org.decide(ben, "host:use", "host:thing:42").allowed
    assert not org.decide(ben, "host:use", "host:thing:43").allowed
    assert [k.name for k in org.commands.module_context("host").contributions("kinds")] == ["own", "x"]
