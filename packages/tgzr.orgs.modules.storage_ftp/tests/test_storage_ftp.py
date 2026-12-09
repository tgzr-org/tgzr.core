"""The FTP storage type on the org (V3-D63): validated against the secrets, the password given
only to members granted on the storage."""

from __future__ import annotations

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import member_token
from packaging.requirements import Requirement
from tgzr.libs.package_management.resolve import Target
from tgzr.orgs.modules.storage.contract import storage_object
from tgzr.orgs.modules.storage.server import module as storage_module
from tgzr.orgs.modules.storage_ftp.server import edge_requirements
from tgzr.orgs.modules.storage_ftp.server import module as ftp_module
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected, EdgeInfo

A = system_principal("test")
CONFIG = {"host": "ftp.partner.example", "root": "/incoming", "user": "studio", "password": "partner-ftp"}


@pytest.fixture
def first_party_modules():
    return [storage_module, ftp_module]


def test_the_password_goes_to_granted_members_only(org, issuer):
    org.seed_access()
    admin = org.authenticator.authenticate(member_token(org, issuer, "alice", "admin"))
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    org.catch_up()
    create = {"name": "partner", "type": "ftp", "config": CONFIG}
    with pytest.raises(CommandRejected, match="no secret 'partner-ftp'"):
        org.commands.execute(admin, "storage.Storage", "create", create)
    org.commands.execute(admin, "secrets.Secret", "create", {"name": "partner-ftp", "value": "hunter2"})
    org.catch_up()
    with pytest.raises(CommandRejected, match="invalid FTP configuration"):
        org.commands.execute(admin, "storage.Storage", "create", {**create, "config": {**CONFIG, "port": 0}})
    sid = org.commands.execute(admin, "storage.Storage", "create", create).aggregate_id
    org.catch_up()
    assert [t.name for t in org.queries.run(ben, "storage", "types", {})] == ["ftp", "nas"]
    with pytest.raises(Forbidden):
        org.queries.run(ben, "storage", "credentials", {"name": "partner"})
    grant = {"object": storage_object(sid), "relation": "user", "subject": "org:self#member"}
    org.commands.execute(A, "access.Tuple", "grant", grant)
    org.catch_up()
    creds = org.queries.run(ben, "storage", "credentials", {"name": "partner"})
    assert creds.values == {"password": "hunter2"} and creds.expires_at is None


def test_members_desktops_get_the_backend():
    target = Target("3.12", "x86_64-manylinux_2_28")
    edge = EdgeInfo(client=Requirement("tgzr.edge.nice_client==0.335"), target=target)
    assert edge_requirements(edge) == ["tgzr.edge.storage.ftp==0.335"]
    assert edge_requirements(EdgeInfo(client=Requirement("other==1"), target=target)) == []
