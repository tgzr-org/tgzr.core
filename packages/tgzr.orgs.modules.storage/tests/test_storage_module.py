"""The storage module (V3-D63, storage.md): definitions, types from modules, credentials per
storage, events for reactors."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from org_conftest import *  # noqa: F403 - the org fixtures (org, issuer...)
from org_conftest import ISSUER, member_token
from pydantic import BaseModel
from tgzr.orgs.contract import SecretRef
from tgzr.orgs.eventstore import AggregateNotFound, EventFilter
from tgzr.orgs.modules.storage import contract
from tgzr.orgs.modules.storage.contract import Credentials, StorageType, storage_object
from tgzr.orgs.modules.storage.server import StorageTypeProvider
from tgzr.orgs.modules.storage.server import module as storage_module
from tgzr.orgs.org.auth import Forbidden, system_principal
from tgzr.orgs.org.modules import CommandRejected, Module

A = system_principal("test")


class FakeConfig(BaseModel):
    host: str
    password: SecretRef


FAKE = StorageType(name="fake", title="Fake", config=FakeConfig)


def _issue(config: FakeConfig, ctx, who: str) -> Credentials:
    """A broker: short-lived credentials derived from the secret (never the secret itself)."""
    secret = ctx.secret(config.password)
    return Credentials(values={"token": f"tok-{len(secret)}"}, expires_at=datetime.now(UTC) + timedelta(hours=1))


fake_module = Module(
    namespace="storage_fake",
    version="1.0.0",
    publisher="platform",
    org_api=">=3,<4",
    requires=("storage",),
    contributes={"storage.types": [StorageTypeProvider(FAKE, _issue)]},
)


@pytest.fixture
def first_party_modules():
    return [storage_module, fake_module]


class Studio:
    def __init__(self, org, issuer) -> None:
        self.org = org
        org.seed_access()
        self.admin = org.authenticator.authenticate(member_token(org, issuer, "alice", "admin"))
        self.ben = org.authenticator.authenticate(member_token(org, issuer, "ben", "member"))
        org.catch_up()

    def create(self, name: str, type_: str, config: dict, who=None) -> str:
        payload = {"name": name, "type": type_, "config": config, "description": f"the {name}"}
        res = self.org.commands.execute(who or self.admin, "storage.Storage", "create", payload)
        self.org.catch_up()
        return res.aggregate_id

    def grant(self, storage_id: str, subject: str) -> None:
        payload = {"object": storage_object(storage_id), "relation": "user", "subject": subject}
        self.org.commands.execute(A, "access.Tuple", "grant", payload)
        self.org.catch_up()

    def q(self, who, name: str, params: dict | None = None):
        return self.org.queries.run(who, "storage", name, params or {})


@pytest.fixture
def studio(org, issuer):
    return Studio(org, issuer)


NAS_CONFIG = {"linux": "/mnt/projects", "windows": r"\\nas\projects"}


def test_types_come_from_modules(studio):
    rows = studio.q(studio.ben, "types")
    assert [r.name for r in rows] == ["fake", "nas"]
    nas = next(r for r in rows if r.name == "nas")
    assert nas.title == "NAS" and set(nas.config_schema["properties"]) == {"linux", "windows", "darwin"}
    fake = next(r for r in rows if r.name == "fake")
    assert fake.config_schema["properties"]["password"]["format"] == "tgzr-secret-ref"


def test_admin_defines_members_list(studio):
    sid = studio.create("projects", "nas", NAS_CONFIG)
    rows = studio.q(studio.ben, "storages")
    assert [(r.id, r.name, r.type, r.config) for r in rows] == [
        (sid, "projects", "nas", {**NAS_CONFIG, "darwin": None})
    ]  # normalized
    with pytest.raises(Forbidden):
        studio.create("mine", "nas", NAS_CONFIG, who=studio.ben)


def test_definitions_are_validated(studio):
    with pytest.raises(CommandRejected, match="no storage type 'github' is installed"):
        studio.create("code", "github", {})
    with pytest.raises(CommandRejected, match="invalid NAS configuration"):
        studio.create("projects", "nas", {"amiga": "dh0:"})
    with pytest.raises(CommandRejected, match="no secret 'ftp-pass'"):
        studio.create("partner", "fake", {"host": "ftp.example", "password": "ftp-pass"})
    studio.create("projects", "nas", NAS_CONFIG)
    with pytest.raises(CommandRejected, match="exists"):
        studio.create("projects", "nas", NAS_CONFIG)


def test_update_and_delete_emit_events_for_reactors(studio):
    sid = studio.create("projects", "nas", NAS_CONFIG)
    new = {"linux": "/mnt/p2"}
    studio.org.commands.execute(studio.admin, "storage.Storage", "update", {"config": new, "description": "moved"}, sid)
    studio.org.commands.execute(studio.admin, "storage.Storage", "delete", {}, sid)
    studio.org.catch_up()
    events = studio.org.store.read(after=0, limit=100, filter=EventFilter.of(stream_ids=[sid]))
    assert [e.event_type for e in events] == [
        "storage.Storage.Created",
        "storage.Storage.Updated",
        "storage.Storage.Deleted",
    ]
    assert events[1].data["config"] == {**new, "windows": None, "darwin": None} and events[2].data == {
        "name": "projects",
        "type": "nas",
    }
    assert studio.q(studio.ben, "storages") == []
    with pytest.raises(AggregateNotFound):
        studio.org.commands.execute(studio.admin, "storage.Storage", "update", {"config": new}, sid)
    studio.create("projects", "nas", NAS_CONFIG)  # the name is free again


def test_credentials_need_a_grant_on_the_storage(studio):
    studio.org.commands.execute(studio.admin, "secrets.Secret", "create", {"name": "ftp-pass", "value": "hunter2"})
    studio.org.catch_up()
    partner = studio.create("partner", "fake", {"host": "ftp.example", "password": "ftp-pass"})
    nas = studio.create("projects", "nas", NAS_CONFIG)
    with pytest.raises(Forbidden):
        studio.q(studio.ben, "credentials", {"name": "partner"})
    studio.grant(partner, f"user:{ISSUER}|ben")
    creds = studio.q(studio.ben, "credentials", {"name": "partner"})
    assert creds.values == {"token": "tok-7"} and creds.expires_at is not None
    with pytest.raises(Forbidden):  # granted per storage
        studio.q(studio.ben, "credentials", {"name": "projects"})
    studio.grant(nas, "org:self#member")
    issued = studio.q(studio.ben, "credentials", {"name": "projects"})
    assert issued.values == {} and issued.expires_at is None  # the NAS: nothing to issue
    assert issued.member_id  # who pushes: the member's opaque id
    assert studio.q(studio.ben, "member_names", {"ids": [issued.member_id]}).keys() == {issued.member_id}
    with pytest.raises(AggregateNotFound):
        studio.q(studio.ben, "credentials", {"name": "nope"})


def test_storage_managers_see_and_grant_who_uses_each_storage(studio):
    """access:read and access:admin on storage:storage are bound to org:self#storage:manager:
    a storage manager who is no org admin lists and grants each storage's users."""
    sid = studio.create("projects", "nas", NAS_CONFIG)
    obj = storage_object(sid)
    who = {"object": obj}
    grant = {"object": obj, "relation": "user", "subject": "org:self#member"}
    with pytest.raises(Forbidden) as refused:
        studio.org.queries.run(studio.ben, "access", "who", who)
    assert "storage:manager on org:self" in refused.value.reason
    studio.org.commands.execute(
        A,
        "access.Tuple",
        "grant",
        {"object": "org:self", "relation": "storage:manager", "subject": f"user:{ISSUER}|ben"},
    )
    studio.org.catch_up()
    assert studio.org.queries.run(studio.ben, "access", "who", who) == []
    studio.org.commands.execute(studio.ben, "access.Tuple", "grant", grant)
    studio.org.catch_up()
    assert [h.subject for h in studio.org.queries.run(studio.ben, "access", "who", who)] == ["org:self#member"]
    decision = studio.org.decide(studio.ben, "access:admin", obj)
    assert decision.allowed and decision.reason.endswith("holds storage:manager on org:self")
    # Only on storages: not on entities, secrets or org:self.
    assert not studio.org.allows(studio.ben, "access:admin", "org:self")
    assert not studio.org.allows(studio.ben, "access:admin", "secret:anything")
    studio.org.commands.execute(studio.ben, "access.Tuple", "revoke", grant)
    studio.org.catch_up()
    assert studio.org.queries.run(studio.ben, "access", "who", who) == []


def test_a_module_binds_another_module_s_permission_only_on_its_own_types():
    with pytest.raises(Exception, match="another module's permission"):
        Module(
            namespace="storage_bad",
            version="1.0.0",
            publisher="platform",
            org_api=">=3,<4",
            access_types={"thing": {"user": ["user"]}},
            permissions={"access:admin": {"entity": ["manager"]}},
        )
    ok = Module(
        namespace="storage_ok",
        version="1.0.0",
        publisher="platform",
        org_api=">=3,<4",
        access_types={"thing": {"user": ["user"]}},
        permissions={"access:admin": {"storage_ok:thing": ["org:self#admin"]}},
    )
    assert "access:admin" in ok.permissions


def test_storage_events_never_hold_a_secret(studio):
    studio.org.commands.execute(studio.admin, "secrets.Secret", "create", {"name": "ftp-pass", "value": "hunter2"})
    studio.org.catch_up()
    sid = studio.create("partner", "fake", {"host": "ftp.example", "password": "ftp-pass"})
    (created,) = studio.org.store.read(after=0, limit=10, filter=EventFilter.of(stream_ids=[sid]))
    assert "hunter2" not in str(created.data)
    assert storage_module.aggregates["storage.Storage"].read_permission == "storage:read"


def test_two_modules_with_one_type_name_are_named(org_settings):
    from tgzr.orgs.org.org import Org

    twin = Module(
        namespace="storage_twin",
        version="1.0.0",
        publisher="platform",
        org_api=">=3,<4",
        requires=("storage",),
        contributes={"storage.types": [StorageTypeProvider(contract.NAS, _issue)]},
    )
    n = Org(org_settings, modules=[storage_module, twin])
    try:
        n.migrate()
        with pytest.raises(CommandRejected, match="two installed modules provide the storage type 'nas'"):
            n.queries.run(A, "storage", "types", {})
    finally:
        n.close()


def test_the_app_comes_with_the_module():
    from packaging.requirements import Requirement
    from tgzr.libs.package_management.resolve import Target
    from tgzr.orgs.org.modules import EdgeInfo

    edge = EdgeInfo(client=Requirement("tgzr.edge.nice_client==0.335"), target=Target("3.12", "x86_64-manylinux_2_28"))
    assert storage_module.edge_requirements(edge) == ["tgzr.edge.nice_apps.storage==0.335"]


def test_a_client_pulls_through_the_org(studio, client, issuer, tmp_path):
    """End to end: tgzr.libs.storage over HTTP, a NAS storage granted to every member."""
    from tgzr.libs.storage import MemorySecrets, NotAllowed, Storages
    from tgzr.libs.storage.nas import NasBackend
    from tgzr.orgs.connect import OrgSession, StaticToken

    nas = tmp_path / "nas"
    (nas / "shots").mkdir(parents=True)
    (nas / "shots" / "a.txt").write_text("A")
    sid = studio.create("projects", "nas", {contract.current_platform(): str(nas)})
    session = OrgSession("http://testserver", StaticToken(issuer.token(sub="ben")), client)
    storages = Storages(
        session.org_url, tmp_path / "cfg", session, backends={"nas": NasBackend}, secrets=MemorySecrets()
    )
    storages.config.set_local_root("projects", str(tmp_path / "local"))
    assert [r.name for r in storages.definitions()] == ["projects"]
    with pytest.raises(NotAllowed):
        storages.storage("projects").list()
    studio.grant(sid, "org:self#member")
    with storages.storage("projects") as s:
        assert s.pull("shots") == ["shots/a.txt"]
    assert (tmp_path / "local" / "shots" / "a.txt").read_text() == "A"


# -- one storage per name, whatever happens at the same moment -------------------------------------------


def _create(studio, name: str):
    payload = {"name": name, "type": "nas", "config": NAS_CONFIG, "description": ""}
    return studio.org.commands.execute(studio.admin, "storage.Storage", "create", payload).aggregate_id


def test_a_name_is_taken_once_at_the_same_moment(studio, monkeypatch):
    import threading

    from tgzr.orgs.org.modules import UniqueValue

    barrier, real, looks, results = threading.Barrier(2), UniqueValue.followed, [], []

    def followed(self, *args, **kw):
        found = real(self, *args, **kw)
        looks.append(1)
        if len(looks) <= 2:  # both look before one writes
            barrier.wait(10)
        return found

    def create() -> None:
        try:
            results.append(_create(studio, "projects"))
        except CommandRejected as e:
            results.append(e)

    monkeypatch.setattr(UniqueValue, "followed", followed)
    threads = [threading.Thread(target=create) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    [made] = [r for r in results if isinstance(r, str)]
    [refused] = [r for r in results if isinstance(r, CommandRejected)]
    assert "'projects' exists" in str(refused)
    studio.org.catch_up()
    assert [r.id for r in studio.q(studio.ben, "storages")] == [made]


def test_a_name_is_taken_before_the_list_shows_it(studio):
    first = _create(studio, "projects")  # nothing follows the log here
    with pytest.raises(CommandRejected, match="exists"):
        _create(studio, "projects")
    studio.org.commands.execute(studio.admin, "storage.Storage", "delete", {}, first)
    second = _create(studio, "projects")
    studio.org.catch_up()
    assert [r.id for r in studio.q(studio.ben, "storages")] == [second]


def test_an_old_log_with_a_name_twice_keeps_the_first(studio):
    """What an org up to 0.401.3 may have in its log. A deleted storage gives no more credentials."""
    from tgzr.orgs.eventstore import AppendContext
    from tgzr.orgs.modules.storage.server import Storage

    org, first = studio.org, _create(studio, "projects")
    second = Storage(name="projects", type="nas", config=NAS_CONFIG)
    org.store.append_aggregates(second, context=AppendContext(actor="org|test", module="storage"))
    studio.grant(first, f"user:{ISSUER}|ben")

    def listed() -> list[str]:
        org.catch_up()
        assert org.followers.status()["storage.storages"]["status"] == "running"
        return [r.id for r in studio.q(studio.ben, "storages")]

    assert listed() == [first]
    org.projections.get("storage.storages").rebuild()
    assert listed() == [first]
    studio.q(studio.ben, "credentials", {"name": "projects"})
    org.commands.execute(studio.admin, "storage.Storage", "delete", {}, first)
    assert listed() == []
    with pytest.raises(AggregateNotFound):
        studio.q(studio.ben, "credentials", {"name": "projects"})
    org.projections.get("storage.storages").rebuild()
    assert listed() == []
