"""The entity_settings_example module: one settings key, inherited per field, editable by
every member (V3-D49)."""

from __future__ import annotations

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.entity_settings_example.server
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from tgzr.orgs.modules.entity_settings_example import contract
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")
KEY = contract.look.name


@pytest.fixture
def first_party_modules():
    return [tgzr.orgs.modules.directory.server.module, tgzr.orgs.modules.entity_settings_example.server.module]


class Tree:
    """PX > EP01 > SH010; ana and bo are plain members, ana sees PX (a viewer, as an admin
    grants a project to people, or to every member with the subject ``org:self#member``)."""

    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        org.seed_entity_types()
        for t, parents in (("episode", ["project"]), ("shot", ["episode"])):
            org.commands.execute(
                A, "entities.EntityType", "define", {"name": t, "title": t, "allowed_parents": parents}
            )
        org.catch_up()

        def make(t: str, code: str, parent: str | None) -> str:
            payload = {"type": t, "code": code, "parent_id": parent}
            return org.commands.execute(A, "entities.Entity", "create", payload).aggregate_id

        self.px = make("project", "PX", None)
        self.ep01 = make("episode", "EP01", self.px)
        self.sh010 = make("shot", "SH010", self.ep01)
        self.ana = org.authenticator.authenticate(member_token(org, issuer, "ana", "member"))
        self.bo = org.authenticator.authenticate(member_token(org, issuer, "bo", "member"))
        grant = {"object": f"entity:{self.px}", "relation": "viewer", "subject": f"user:{ISSUER}|ana"}
        org.commands.execute(A, "access.Tuple", "grant", grant)
        org.catch_up()

    def set(self, entity_id, values, who=None):
        payload = {"entity_id": entity_id, "key": KEY, "values": values}
        self.org.commands.execute(who or self.ana, "settings.Value", "set", payload)
        self.org.catch_up()

    def unset(self, entity_id, fields):
        payload = {"entity_id": entity_id, "key": KEY, "fields": fields}
        self.org.commands.execute(self.ana, "settings.Value", "unset", payload)
        self.org.catch_up()

    def effective(self, entity_id):
        return self.org.queries.run(self.ana, "settings", "effective", {"entity_id": entity_id, "key": KEY})


@pytest.fixture
def tree(org, issuer):
    return Tree(org, issuer)


def test_the_key_is_published_with_its_schema_and_permission(tree):
    keys = {k.name: k for k in tree.org.queries.run(tree.ana, "settings", "keys", {})}
    assert keys[KEY].write == contract.PERM_EDIT and keys[KEY].title == "Look"
    assert set(keys[KEY].schema_["properties"]) == {"color", "tags"}


def test_each_field_is_inherited_overridden_and_reset_on_its_own(tree):
    tree.set(tree.px, {"color": "#ff0000", "tags": ["hero", "night"]})  # a plain member may
    e = tree.effective(tree.sh010)
    assert e.values == {"color": "#ff0000", "tags": ["hero", "night"]}
    assert e.sources["color"].label == "PX" and e.sources["tags"].label == "PX"
    tree.set(tree.sh010, {"color": "#00ff00"})  # override one field, inherit the other
    e = tree.effective(tree.sh010)
    assert e.values == {"color": "#00ff00", "tags": ["hero", "night"]}
    assert e.sources["color"].label == "SH010" and e.sources["tags"].label == "PX"
    tree.unset(tree.sh010, ["color"])  # reset to inherited
    assert tree.effective(tree.sh010).values["color"] == "#ff0000"
    assert contract.look.validate(tree.effective(tree.ep01).values).tags == ["hero", "night"]


def test_a_lower_tag_list_replaces_the_inherited_one(tree):
    tree.set(None, {"tags": ["studio"]})
    tree.set(tree.ep01, {"tags": ["day"]})
    e = tree.effective(tree.sh010)
    assert e.values["tags"] == ["day"] and e.sources["tags"].label == "EP01"  # not merged
    assert tree.effective(tree.px).values == {"color": "#808080", "tags": ["studio"]}


def test_an_invalid_color_is_refused(tree):
    with pytest.raises(CommandRejected, match="invalid value: color"):
        tree.set(tree.px, {"color": "red"})


def test_whoever_sees_an_entity_edits_it_and_every_member_edits_the_root(tree):
    tree.set(None, {"color": "#123456"}, who=tree.bo)  # org:self#member: every member
    with pytest.raises(Forbidden, match="entity_settings_example:edit"):
        tree.set(tree.px, {"color": "#654321"}, who=tree.bo)  # bo does not see PX
    tree.set(tree.sh010, {"color": "#654321"})  # ana sees PX, so everything under it
