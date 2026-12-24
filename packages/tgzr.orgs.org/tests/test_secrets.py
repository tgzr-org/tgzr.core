"""The secrets builtin (V3-D62, secrets.md): grants per secret, no value at rest, values
erased on rotation and delete."""

from __future__ import annotations

import pytest
from org_conftest import ISSUER, member_token
from sqlalchemy import inspect, text
from tgzr.orgs.contract.builtins.secrets import secret_object
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected

A = system_principal("test")


class Secrets:
    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        self.admin = org.authenticator.authenticate(member_token(org, issuer, "alice", "admin"))
        self.ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
        self.cy = org.authenticator.authenticate(member_token(org, issuer, "cy", "member"))
        org.catch_up()

    def create(self, name: str, value: str, who=None) -> str:
        res = self.org.commands.execute(
            who or self.admin, "secrets.Secret", "create", {"name": name, "description": "for tests", "value": value}
        )
        self.org.catch_up()
        return res.aggregate_id

    def set_value(self, secret_id: str, value: str) -> None:
        self.org.commands.execute(self.admin, "secrets.Secret", "set_value", {"value": value}, secret_id)
        self.org.catch_up()

    def delete(self, secret_id: str) -> None:
        self.org.commands.execute(self.admin, "secrets.Secret", "delete", {}, secret_id)
        self.org.catch_up()

    def grant(self, secret_id: str, subject: str) -> None:
        self.org.commands.execute(
            A, "access.Tuple", "grant", {"object": secret_object(secret_id), "relation": "user", "subject": subject}
        )
        self.org.catch_up()

    def reveal(self, who, name: str) -> str:
        return self.org.queries.run(who, "secrets", "reveal", {"name": name}).value


@pytest.fixture
def secrets(org, issuer):
    return Secrets(org, issuer)


def _plaintext_anywhere(org, needle: str) -> list[str]:
    """Tables whose rows contain ``needle`` in clear (the log keeps values encrypted)."""
    found: list[str] = []
    schema = org.settings.pg_schema if org.settings.db_backend == "postgres" else None
    prefix = f'"{schema}".' if schema else ""
    with org.engine.connect() as conn:
        for t in inspect(conn).get_table_names(schema=schema):
            for row in conn.execute(text(f'SELECT * FROM {prefix}"{t}"')):
                if any(needle in str(v) for v in row):
                    found.append(t)
                    break
    return found


def test_admin_creates_lists_and_reveals(secrets):
    sid = secrets.create("ftp-password", "s3cr3t-value-1")
    # Members do not even list secret names; secret managers do.
    with pytest.raises(Forbidden):
        secrets.org.queries.run(secrets.ben, "secrets", "list", {})
    secrets.org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": "org:self", "relation": "secrets:manager", "subject": f"user:{ISSUER}|ben"},
    )
    secrets.org.catch_up()
    rows = secrets.org.queries.run(secrets.ben, "secrets", "list", {})
    assert [(r.id, r.name, r.description) for r in rows] == [(sid, "ftp-password", "for tests")]
    assert secrets.reveal(secrets.admin, "ftp-password") == "s3cr3t-value-1"


def test_reveal_needs_a_grant_on_the_secret(secrets):
    sid = secrets.create("ftp-password", "s3cr3t-value-1")
    other = secrets.create("s3-key", "s3cr3t-value-2")
    with pytest.raises(Forbidden):
        secrets.reveal(secrets.ben, "ftp-password")
    secrets.org.commands.execute(
        A, "access.Tuple", "grant", {"object": "group:layout", "relation": "member", "subject": f"user:{ISSUER}|ben"}
    )
    secrets.grant(sid, "group:layout#member")
    assert secrets.reveal(secrets.ben, "ftp-password") == "s3cr3t-value-1"
    with pytest.raises(Forbidden):  # granted per secret
        secrets.reveal(secrets.ben, "s3-key")
    with pytest.raises(Forbidden):
        secrets.reveal(secrets.cy, "ftp-password")
    secrets.grant(other, "org:self#member")  # every member
    assert secrets.reveal(secrets.cy, "s3-key") == "s3cr3t-value-2"


def test_secret_managers_grant_who_reveals_each_secret(secrets):
    """access:read and access:admin on secret objects are bound to org:self#secrets:manager."""
    sid = secrets.create("ftp-password", "s3cr3t-value-1")
    grant = {"object": secret_object(sid), "relation": "user", "subject": f"user:{ISSUER}|cy"}
    with pytest.raises(Forbidden):
        secrets.org.commands.execute(secrets.ben, "access.Tuple", "grant", grant)
    secrets.org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": "org:self", "relation": "secrets:manager", "subject": f"user:{ISSUER}|ben"},
    )
    secrets.org.catch_up()
    secrets.org.commands.execute(secrets.ben, "access.Tuple", "grant", grant)
    secrets.org.catch_up()
    holders = secrets.org.queries.run(secrets.ben, "access", "who", {"object": secret_object(sid)})
    assert [h.subject for h in holders] == [f"user:{ISSUER}|cy"]
    assert secrets.reveal(secrets.cy, "ftp-password") == "s3cr3t-value-1"
    with pytest.raises(Forbidden):  # managing who reveals is not revealing
        secrets.reveal(secrets.ben, "ftp-password")


def test_only_admins_manage_secrets(secrets):
    with pytest.raises(Forbidden):
        secrets.create("mine", "value", who=secrets.ben)


def test_names_are_unique_and_valid(secrets):
    secrets.create("ftp-password", "a")
    with pytest.raises(CommandRejected, match="exists"):
        secrets.create("ftp-password", "b")
    with pytest.raises(Exception, match="pattern"):
        secrets.create("Not A Name", "b")


def test_no_value_at_rest_in_clear(secrets):
    secrets.create("ftp-password", "s3cr3t-value-1")
    assert _plaintext_anywhere(secrets.org, "s3cr3t-value-1") == []


def test_events_are_for_admins_only(secrets):
    spec = secrets.org.registry.aggregates["secrets.Secret"]
    assert spec.read_permission == "secrets:admin"
    assert not secrets.org.decide(secrets.ben, "secrets:admin").allowed


def test_rotation_erases_the_old_value(secrets):
    sid = secrets.create("ftp-password", "old-value-1")
    secrets.set_value(sid, "new-value-2")
    assert secrets.reveal(secrets.admin, "ftp-password") == "new-value-2"
    events = secrets.org.store.read(after=0, limit=100, filter=EventFilter.of(stream_ids=[sid]))
    created, rotated = events
    assert created.data["value"] is None  # its key is gone: unreadable, the log included
    assert rotated.data["value"] == "new-value-2"
    assert secrets.org.keystore.is_erased(created.data["value_id"])


def test_delete_erases_the_value_and_frees_the_name(secrets):
    sid = secrets.create("ftp-password", "value-1")
    secrets.delete(sid)
    events = secrets.org.store.read(after=0, limit=100, filter=EventFilter.of(stream_ids=[sid]))
    assert events[0].data["value"] is None
    with pytest.raises(AggregateNotFound):
        secrets.reveal(secrets.admin, "ftp-password")
    with pytest.raises(AggregateNotFound):
        secrets.set_value(sid, "again")
    secrets.create("ftp-password", "value-2")
    assert secrets.reveal(secrets.admin, "ftp-password") == "value-2"


def test_module_code_reads_values_without_a_grant(secrets):
    secrets.create("ftp-password", "value-1")
    ctx = secrets.org.commands.module_context("tasks")
    assert ctx.has_secret("ftp-password") and not ctx.has_secret("nope")
    assert ctx.secret("ftp-password") == "value-1"
    with pytest.raises(CommandRejected, match="no secret 'nope'"):
        ctx.secret("nope")
