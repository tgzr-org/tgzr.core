import pytest
from tgzr.edge.nice_client.session import Profile


def test_profile_reads_the_orgs_display_fields():
    p = Profile.from_me(
        {
            "subject": "https://id.example|abc",
            "issuer": "https://id.example",
            "name": "Alice Liddell",
            "display_name": "Alice Liddell",
            "preferred_username": "alice.l",
            "picture": "https://img.example/a.png",
            "member": "m1",
        }
    )
    assert (p.name, p.display_name, p.preferred_username, p.picture, p.member) == (
        "Alice Liddell",
        "Alice Liddell",
        "alice.l",
        "https://img.example/a.png",
        "m1",
    )


def test_profile_needs_the_member_and_display_name():
    with pytest.raises(KeyError):
        Profile.from_me({"subject": "https://id.example|abc", "issuer": "https://id.example"})
