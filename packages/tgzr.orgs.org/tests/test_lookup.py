"""``org.lookup`` (V3-D45): member and group names for pickers and mentions, open to everyone
signed in, never emails."""

from __future__ import annotations

from org_conftest import ISSUER, add_member
from tgzr.orgs.org.auth import system_principal

A = system_principal("test")


def grant(org, obj: str, subject: str) -> None:
    org.commands.execute(A, "access.Tuple", "grant", {"object": obj, "relation": "member", "subject": subject})


def lookup(org, **params) -> list[tuple[str, str, str]]:
    org.catch_up()
    return [(r.kind, r.id, r.name) for r in org.queries.run(A, "org", "lookup", params)]


def test_members_and_groups_by_name_and_a_groups_members(org):
    zara = add_member(org, "zara")
    zeke = add_member(org, "zeke")
    zoe = add_member(org, "zoe")
    grant(org, "group:layout", f"user:{ISSUER}|zeke")
    grant(org, "group:leads", f"user:{ISSUER}|zoe")
    grant(org, "group:leads", "group:layout#member")  # nested: layout's members are leads too

    assert lookup(org, text="z", kinds=["member"]) == [
        ("member", f"member:{zara}", "zara"),
        ("member", f"member:{zeke}", "zeke"),
        ("member", f"member:{zoe}", "zoe"),
    ]
    assert ("group", "group:layout", "layout") in lookup(org, text="LAY")  # case-insensitive
    assert lookup(org, text="", group="leads") == [
        ("member", f"member:{zeke}", "zeke"),  # through layout
        ("member", f"member:{zoe}", "zoe"),
    ]
    assert lookup(org, text="o", group="leads") == [("member", f"member:{zoe}", "zoe")]
    assert lookup(org, group="nobody") == []
    rows = org.queries.run(A, "org", "lookup", {"text": "z"})
    assert all("@" not in r.name for r in rows)  # names, never emails


def test_names_by_id_for_a_prefilled_picker(org):
    """``ids``: the names of those members and groups, in the order given; unknown ones and
    members no longer active are left out; ``kinds`` still applies."""
    import pytest
    from pydantic import ValidationError
    from tgzr.orgs.contract.builtins.org import LookupParams

    zara = add_member(org, "zara")
    zeke = add_member(org, "zeke")
    grant(org, "group:layout", f"user:{ISSUER}|zeke")
    ids = [f"member:{zeke}", "group:layout", "member:nobody", "group:nope", f"member:{zara}"]
    assert lookup(org, ids=ids) == [
        ("member", f"member:{zeke}", "zeke"),
        ("group", "group:layout", "layout"),
        ("member", f"member:{zara}", "zara"),
    ]
    assert lookup(org, ids=ids, kinds=["group"]) == [("group", "group:layout", "layout")]
    assert lookup(org, ids=[]) == []
    org.commands.execute(A, "org.Member", "suspend", {}, zara)
    assert lookup(org, ids=[f"member:{zara}"]) == []  # not active: as unknown
    with pytest.raises(ValidationError):
        LookupParams(ids=["entity:x"])
