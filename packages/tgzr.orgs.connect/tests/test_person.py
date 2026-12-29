"""Whose a token is, and where a person's files are (V3-D94)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from tgzr.orgs.connect import person_of
from tgzr.orgs.connect.home import org_apps_dir, person_apps_dir


def jwt(**claims: str) -> str:
    return f"h.{base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')}.s"


def test_a_person_is_the_provider_and_the_id_there():
    alice = person_of(jwt(iss="https://id.test", sub="alice", aud="one org"))
    assert alice == person_of(jwt(iss="https://id.test", sub="alice", aud="another org"))
    assert alice is not None and alice.isalnum() and "alice" not in alice
    assert alice != person_of(jwt(iss="https://id.test", sub="carol"))
    assert alice != person_of(jwt(iss="https://other.test", sub="alice"))
    for token in ("", "tok", "a.b.c", jwt(sub="alice"), jwt(iss="https://id.test"), "h.W10.s"):
        assert person_of(token) is None


def test_a_person_s_files_are_apart():
    home, org = Path("/home/tgzr"), "https://org.test:8443"
    assert org_apps_dir(home, org) == home / "orgs/org.test_8443/apps"
    assert person_apps_dir(home, org, "a1") == home / "orgs/org.test_8443/people/a1/apps"
    for bad in ("", "..", "a/b"):
        with pytest.raises(ValueError):
            person_apps_dir(home, org, bad)
