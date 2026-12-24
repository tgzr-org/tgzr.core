"""The authorization model, permission bindings and tuple syntax (no database)."""

from __future__ import annotations

import pytest
from tgzr.orgs.contract.builtins import access as contract
from tgzr.orgs.org.access import (
    BUILTIN_MODEL,
    AccessModelError,
    AuthorizationModel,
    Bindings,
    ObjectTypeDef,
    RelationDef,
    TupleSyntaxError,
    parse_object,
    parse_subject,
    parse_tuple,
)

ALICE = "user:https://id.example.net|alice"


def test_parse_and_format_tuples():
    t = parse_tuple(f"entity:8c0e#editor@{ALICE}")
    assert (t.object.type, t.object.id, t.relation, t.subject.kind) == ("entity", "8c0e", "editor", "user")
    assert str(t) == f"entity:8c0e#editor@{ALICE}"
    u = parse_tuple("entity:8c0e#viewer@group:compositors#member")
    assert u.subject.kind == "userset" and u.subject.userset == parse_object("group:compositors")
    assert u.subject.relation == "member"
    assert parse_object("tickets:queue:42").type == "tickets:queue"
    assert parse_object("org:link:vendorB").type == "org"
    assert parse_subject("*").kind == "everyone"
    assert parse_subject("service:tracker").kind == "service"
    assert t.stream_id == contract.tuple_stream_id("entity:8c0e", "editor", ALICE)
    assert t.data() == {"object": "entity:8c0e", "relation": "editor", "subject": ALICE}


@pytest.mark.parametrize(
    "text",
    ["entity8c0e#editor@*", "entity:8c0e@*", "entity:8c0e#editor", "tickets:42#x@*", "entity:a#Editor@*"],
)
def test_bad_tuples_say_how_to_write_them(text):
    with pytest.raises(TupleSyntaxError, match="write"):
        parse_tuple(text)


def test_bad_subjects():
    for bad in ("user:nobar", "group:x", "group:x#", "service:"):
        with pytest.raises(TupleSyntaxError):
            parse_subject(bad)


def test_contract_patterns_accept_the_spec_examples():
    contract.Grant(object="entity:8c0e", relation="editor", subject=ALICE)
    contract.Grant(object="org:self", relation="admin", subject="group:admins#member")
    contract.Grant(object="entity:proj42", relation="contributor", subject="org:link:vendorB")
    contract.Grant(object="org:self", relation="member", subject="*")
    with pytest.raises(ValueError):
        contract.Grant(object="entity 8c0e", relation="editor", subject=ALICE)
    assert contract.grant.name == "access.Tuple.grant" and contract.check.name == "access.check"


def test_reach_of_the_builtin_model():
    m = BUILTIN_MODEL
    assert m.reach("entity", "owner") == {"owner": 0}
    assert m.reach("entity", "manager") == {"manager": None, "owner": None}
    assert set(m.reach("entity", "viewer")) == {"viewer", "contributor", "editor", "manager", "owner"}
    assert m.granted_by("entity", "owner", 0) == ["contributor", "editor", "manager", "owner", "viewer"]
    assert m.granted_by("entity", "owner", 2) == ["contributor", "editor", "manager", "viewer"]
    assert m.reach("org", "member") == {"member": 0, "admin": 0}


def test_reach_with_a_non_inheriting_middle_relation():
    # lead inherits, approver (included by lead) does not: an approver of the parent
    # is nothing on the child, a lead of the parent is a lead (hence approver) everywhere.
    m = AuthorizationModel(
        types={
            "entity": ObjectTypeDef(
                tree=True,
                relations={
                    "parent": RelationDef(types=["entity"]),
                    "approver": RelationDef(types=["user"], includes=["lead"]),
                    "lead": RelationDef(types=["user"], inherit_from="parent"),
                },
            )
        }
    )
    assert m.reach("entity", "approver") == {"approver": 0, "lead": None}


def test_model_validation():
    with pytest.raises(AccessModelError, match="cycle"):
        AuthorizationModel(
            types={
                "group": ObjectTypeDef(
                    relations={
                        "a": RelationDef(types=["user"], includes=["b"]),
                        "b": RelationDef(types=["user"], includes=["a"]),
                    }
                )
            }
        )
    with pytest.raises(AccessModelError, match="not a relation"):
        AuthorizationModel(types={"group": ObjectTypeDef(relations={"a": RelationDef(includes=["zz"])})})
    with pytest.raises(AccessModelError, match="tree type"):
        AuthorizationModel(types={"group": ObjectTypeDef(relations={"a": RelationDef(inherit_from="parent")})})
    with pytest.raises(AccessModelError, match="unknown subject type"):
        AuthorizationModel(types={"group": ObjectTypeDef(relations={"a": RelationDef(types=["robot"])})})


def test_module_extension():
    m = BUILTIN_MODEL.extend(
        "tickets",
        types={"tickets:queue": ObjectTypeDef(relations={"agent": RelationDef(types=["user", "userset"])})},
        relations={"entity": {"tickets:watcher": RelationDef(types=["user"], inherit_from="parent")}},
    )
    assert m.relation("tickets:queue", "agent").types == ["user", "userset"]
    assert m.reach("entity", "tickets:watcher") == {"tickets:watcher": None}
    m.validate_tuple(parse_tuple(f"tickets:queue:42#agent@{ALICE}"))
    with pytest.raises(AccessModelError, match="name it 'tickets:<type>'"):
        BUILTIN_MODEL.extend("tickets", types={"queue": ObjectTypeDef(relations={})})
    with pytest.raises(AccessModelError, match="name it 'tickets:<relation>'"):
        BUILTIN_MODEL.extend("tickets", relations={"entity": {"watcher": RelationDef(types=["user"])}})


def test_validate_tuple():
    v = BUILTIN_MODEL.validate_tuple
    v(parse_tuple(f"entity:x#editor@{ALICE}"))
    v(parse_tuple("org:self#member@*"))
    v(parse_tuple("group:a#member@group:b#member"))
    v(parse_tuple("entity:x#viewer@org:link:vendorB"))
    for bad, why in [
        ("group:a#member@*", "only allowed on org:self#member"),
        ("org:self#reactor@" + ALICE, "takes subjects of type"),
        ("entity:x#parent@entity:y#viewer", "parent relation"),
        ("entity:x#boss@" + ALICE, "no relation 'boss'"),
        ("widgets:w:1#x@" + ALICE, "unknown object type"),
        ("entity:x#viewer@group:a#owner", "no relation 'owner'"),
        ("entity:x#viewer@org:link:vendorB#artist", "a linked org has no members in this org"),
    ]:
        with pytest.raises(AccessModelError, match=why):
            v(parse_tuple(bad))


def test_bindings():
    b = Bindings({"tasks:read": {"entity": "viewer", "org": "member"}})
    assert b.relations_for("tasks:read", "entity") == ("viewer",)
    assert b.relations_for("tasks:read", "group") == ()
    b2 = b.with_overrides({"tasks:read": {"entity": ["contributor"]}})
    assert b2.relations_for("tasks:read", "entity") == ("contributor",)
    assert b2.relations_for("tasks:read", "org") == ()  # an override replaces every binding
    b.validate(BUILTIN_MODEL)
    with pytest.raises(AccessModelError, match="no relation 'boss'"):
        Bindings({"x:y": {"entity": "boss"}}).validate(BUILTIN_MODEL)
