"""Milestone 6: personal data encryption and crypto-shredding (spec: Data
protection and erasure, Testing requirements)."""

from __future__ import annotations

import base64
import json
import os

import pytest
import tgzr.orgs.modules.directory.server
from cryptography.exceptions import InvalidTag
from org_conftest import add_member, bearer, make_org_settings, member_token, new_project, new_task, post_path
from sqlalchemy import select
from tgzr.orgs.eventstore.crypto import SqlKeyStore, generate_master_key
from tgzr.orgs.eventstore.schema import events, subject_keys
from tgzr.orgs.modules.directory.server import people
from tgzr.orgs.modules.tasks.server import task_people
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.org import Org, OrgError

ADMIN = system_principal("test")


def register(org, name, email):
    return org.commands.execute(ADMIN, "directory.Person", "register", {"name": name, "email": email}).aggregate_id


def test_personal_fields_are_encrypted_at_rest_with_wrapped_keys(org):
    pid = register(org, "Ada Lovelace", "ada@analytical.engine")
    with org.engine.connect() as c:  # the raw rows, as stored
        raw = c.execute(select(events.c.data).order_by(events.c.position)).scalars().all()
    blob = json.dumps(raw).encode()
    assert b"Ada Lovelace" not in blob and b"analytical" not in blob
    assert b"__pd__" in blob
    # Reads are transparent for modules.
    assert org.store.read(after=0)[-1].data == {
        "name": "Ada Lovelace",
        "email": "ada@analytical.engine",
        "member_id": None,
    }
    # Members' emails too (D52).
    assert b"alice@test.example" not in blob
    # The per-person key is stored wrapped by the master key.
    with org.engine.connect() as c:
        wrapped = c.execute(select(subject_keys.c.wrapped_key).where(subject_keys.c.subject_id == pid)).scalar_one()
    real = org.keystore.get(pid)
    assert real not in wrapped
    with pytest.raises(InvalidTag):
        SqlKeyStore(org.engine, generate_master_key()).get(pid)


def test_erasure_removes_personal_data_everywhere(client, org, issuer):
    admin = issuer.token()
    ada = register(org, "Ada", "ada@x.io")
    bob = register(org, "Bob", "bob@x.io")
    org.catch_up()
    org.catch_up()  # tasks.board learns about ada
    new_task(org, "engine", new_project(org), assignee=ada)
    org.commands.execute(ADMIN, "directory.Person", "rename", {"name": "Ada L."}, ada)
    org.catch_up()

    # Staff may not erase.
    staff = member_token(org, issuer, "s", "member")
    assert client.post(f"/admin/subjects/{ada}/erase", headers=bearer(staff)).status_code == 403

    r = client.post(f"/admin/subjects/{ada}/erase", headers=bearer(admin))
    assert r.status_code == 200, r.text
    assert r.json()["key_existed"] is True
    assert set(r.json()["rebuilt"]) == {
        "avatar.avatars",
        "directory.people",
        "org.members",
        "tasks.board",
        "user_documents.documents",
    }

    # Projections and queries.
    rows = {p["id"]: p for p in client.get("/queries/directory/people", headers=bearer(admin)).json()}
    assert rows[ada]["name"] is None and rows[ada]["email"] is None
    assert rows[bob]["name"] == "Bob" and rows[bob]["email"] == "bob@x.io"
    board = client.get("/queries/tasks/board", headers=bearer(admin)).json()
    assert board[0]["assignee_id"] == ada and board[0]["assignee_name"] is None

    # Replay: the log endpoint and a fresh rebuild.
    evs = client.get("/events", params={"limit": 100}, headers=bearer(admin)).json()
    ada_events = [e for e in evs if e["aggregate_id"] == ada]
    assert ada_events and all(e["data"].get("name") is None and e["data"].get("email") is None for e in ada_events)
    org.projections.get("directory.people").rebuild()
    org.projections.get("tasks.board").rebuild()
    with org.read_engine.connect() as c:
        assert c.execute(select(people.c.name, people.c.email).where(people.c.id == ada)).one() == (None, None)
        assert c.execute(select(task_people.c.name).where(task_people.c.person_id == ada)).scalar_one() is None

    # Aggregate state.
    p = org.store.load(tgzr.orgs.modules.directory.server.Person, ada)
    assert p.name is None and p.email is None

    # The log as clients read it (/events; the SSE stream reads the same way).
    got = client.get("/events", params={"after": 0, "limit": 1000, "stream_ids": ada}, headers=bearer(admin)).json()
    assert got and all(e["data"].get("name") is None and e["data"].get("email") is None for e in got)

    # The plaintext is gone from the whole database (log, keys, projections).
    if org.settings.db_backend == "sqlite":
        org.engine.dispose()
        with open(org.settings.sqlite_path, "rb") as f:
            raw = f.read()
        wal = org.settings.sqlite_path + "-wal"
        if os.path.exists(wal):
            raw += open(wal, "rb").read()
        assert b"ada@x.io" not in raw

    # No new personal data for an erased subject.
    r = post_path(
        client, f"/aggregates/directory.Person/{ada}/commands/rename", json={"name": "Ada again"}, headers=bearer(admin)
    )
    assert r.status_code == 409


def test_org_refuses_to_start_without_master_key(config, tmp_path, issuer, first_party_modules):
    settings = make_org_settings(config, tmp_path, master_key=None)
    n = Org(settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    try:
        n.migrate()
        with pytest.raises(OrgError, match="master_key"):
            n.start()
    finally:
        n.close()


def test_master_key_must_be_32_bytes(org):
    with pytest.raises(ValueError):
        SqlKeyStore(org.engine, base64.b64encode(b"short").decode())


def test_erasure_removes_the_members_avatar(client, org, issuer):
    """V3-D81: a member's picture is personal data; erasing the member removes it."""
    admin = bearer(issuer.token())
    ada, bob = add_member(org, "ada", "member"), add_member(org, "bob", "member")
    for sub in ("ada", "bob"):
        r = post_path(
            client,
            "/aggregates/avatar.Avatar/commands/set_picture",
            json={"picture": f"https://pictures.example/{sub}.png"},
            headers=bearer(issuer.token(sub=sub)),
        )
        assert r.status_code == 200, r.text
    org.catch_up()

    def pictures() -> dict[str, str | None]:
        r = client.post("/queries", json={"query": "avatar.avatars", "params": {"members": [ada, bob]}}, headers=admin)
        assert r.status_code == 200, r.text
        return {row["member"]: row["picture"] for row in r.json()["result"]}

    assert pictures() == {ada: "https://pictures.example/ada.png", bob: "https://pictures.example/bob.png"}
    r = client.post(f"/admin/subjects/{ada}/erase", headers=admin)
    assert r.status_code == 200, r.text
    assert "avatar.avatars" in r.json()["rebuilt"]
    assert pictures() == {ada: None, bob: "https://pictures.example/bob.png"}
    with org.engine.connect() as c:  # the events keep it encrypted (and its key is gone now)
        raw = json.dumps(c.execute(select(events.c.data)).scalars().all())
    assert "pictures.example/ada" not in raw
