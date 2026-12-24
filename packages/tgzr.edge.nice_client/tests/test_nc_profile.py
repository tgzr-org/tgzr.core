import pytest
from tgzr.edge.nice_client.session import Profile


def test_profile_reads_the_orgs_display_fields():
    p = Profile.from_me(
        {
            "subject": "https://id.example|abc",
            "name": "Alice Liddell",
            "display_name": "Alice Liddell",
            "preferred_username": "alice.l",
            "picture": "https://img.example/a.png",
        }
    )
    assert (p.name, p.display_name, p.preferred_username, p.picture) == (
        "Alice Liddell",
        "Alice Liddell",
        "alice.l",
        "https://img.example/a.png",
    )


def test_profile_of_an_older_org_falls_back_to_the_subject_tail():
    p = Profile.from_me({"subject": "https://id.example|abc"})
    assert p.display_name == "abc" and p.name == "" and p.picture is None
