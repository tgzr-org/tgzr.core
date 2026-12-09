"""The naming module on the org (V3-D64): the scheme key on the org root and top-level
entities only, checked against the installed schemes; the schemes query; a client naming
against the org."""

from __future__ import annotations

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from pydantic import BaseModel
from tgzr.orgs.modules.naming.contract import NamingSettings, scheme_key, schemes
from tgzr.orgs.modules.naming.server import SchemeProvider
from tgzr.orgs.modules.naming.server import module as naming_module
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.modules import CommandRejected, Module, ModuleDefinitionError

A = system_principal("test")


class SepOptions(BaseModel):
    sep: str = "_"


extra = Module(
    namespace="naming_sep",
    version="1.0.0",
    publisher="platform",
    org_api=">=2.2,<3",
    requires=("naming",),
    contributes={"naming.schemes": [SchemeProvider("sep", "Separated", SepOptions)]},
)


@pytest.fixture
def first_party_modules():
    return [naming_module, extra]


def _tree(org):
    org.seed_access()
    org.seed_entity_types()
    org.commands.execute(
        A, "entities.EntityType", "define", {"name": "shot", "title": "Shot", "allowed_parents": ["project"]}
    )
    org.catch_up()

    def make(t, code, parent=None):
        return org.commands.execute(
            A, "entities.Entity", "create", {"type": t, "code": code, "parent_id": parent}
        ).aggregate_id

    px = make("project", "PX")
    sh010 = make("shot", "SH010", px)
    org.catch_up()
    return px, sh010


def _set(org, entity_id, values):
    org.commands.execute(A, "settings.Value", "set", {"entity_id": entity_id, "key": "naming.scheme", "values": values})
    org.catch_up()


def test_the_scheme_is_set_on_top_level_entities_and_checked(org):
    px, sh010 = _tree(org)
    _set(org, None, {"scheme": "default"})
    _set(org, px, {"scheme": "sep", "options": {"sep": "."}})
    with pytest.raises(CommandRejected, match="top-level entity only"):
        _set(org, sh010, {"scheme": "default"})
    with pytest.raises(CommandRejected, match="install the org module providing it"):
        _set(org, px, {"scheme": "nope"})
    with pytest.raises(CommandRejected, match="options of the naming scheme 'sep'"):
        _set(org, px, {"options": {"sep": 3}})
    with pytest.raises(CommandRejected, match="with its options"):
        org.commands.execute(
            A, "settings.Value", "unset", {"entity_id": px, "key": "naming.scheme", "fields": ["scheme"]}
        )
    effective = org.queries.run(A, "settings", "effective", {"entity_id": sh010, "key": "naming.scheme"})
    assert NamingSettings.model_validate(effective.values) == NamingSettings(scheme="sep", options={"sep": "."})
    assert scheme_key.name == "naming.scheme"


def test_installed_schemes_for_members(org, issuer):
    _tree(org)
    ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
    org.catch_up()
    rows = org.queries.run(ben, "naming", "schemes", {})
    assert [(r.name, r.title) for r in rows] == [("default", "Codes"), ("sep", "Separated")]
    assert rows[1].options_schema["properties"]["sep"]["default"] == "_"
    assert schemes.name == "naming.schemes"


def test_scheme_providers_are_checked():
    class Required(BaseModel):
        root: str

    with pytest.raises(ModuleDefinitionError, match="needs a default"):
        SchemeProvider("bad", "Bad", Required)
    with pytest.raises(ModuleDefinitionError, match="expected"):
        SchemeProvider("Bad Name", "Bad")


def test_a_client_names_against_the_org(org, issuer, client):
    from tgzr.libs.naming import FileSpec, Naming
    from tgzr.orgs.connect import OrgSession, StaticToken

    px, sh010 = _tree(org)
    member_token(org, issuer, "ben", "member")
    grant = {"object": f"entity:{px}", "relation": "viewer", "subject": f"user:{ISSUER}|ben"}
    org.commands.execute(A, "access.Tuple", "grant", grant)  # a viewer of PX reads its naming
    org.catch_up()
    session = OrgSession("http://testserver", StaticToken(issuer.token(sub="ben")), client)
    naming = Naming(session)
    path = naming.file(sh010, FileSpec(name="comp", version=1, ext="exr"))
    assert path == "PX/SH010/SH010-comp-v001.exr"
    found = naming.entity_of(path)
    assert (found.entity.id, found.spec) == (sh010, FileSpec(name="comp", version=1, ext="exr"))
    _set(org, px, {"scheme": "sep"})  # no client package for it on this computer
    from tgzr.libs.naming import UnknownScheme

    with pytest.raises(UnknownScheme, match="no client package"):
        naming.folder(sh010)
