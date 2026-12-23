"""Milestone 4: module system: loading, trust, ownership, migrations,
upgrades with upcasters, reactions, uninstall."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import tgzr.orgs.modules.directory.server
import tgzr.orgs.modules.tasks.server
from org_conftest import make_org_settings, new_project, new_task
from sqlalchemy import Column, MetaData, String, Table, inspect, select
from tgzr.orgs.eventstore import AppendContext, ConcurrencyError, FollowerScheduler, Tracking
from tgzr.orgs.modules.tasks.server import Assignment as Task
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.db import StoreConfig
from tgzr.orgs.org.modules import Module, NoPayload, OrgAggregate, Projection, event
from tgzr.orgs.org.modules.api import CommandRejected, ModuleDefinitionError
from tgzr.orgs.org.modules.context import OwnershipError, ReactionCtx
from tgzr.orgs.org.modules.loader import ModuleLoadError, build_registry, check_provenance, discover
from tgzr.orgs.org.org import Org, OrgError, installed_modules
from tgzr.orgs.org.reactions import ReactionFollower

FIXTURES = Path(__file__).parent / "fixtures"
CTX_X = AppendContext(actor="x", module="tasks")
ADMIN = system_principal("test")


def person(org, name="Ada", email="ada@x.io") -> str:
    return org.commands.execute(ADMIN, "directory.Person", "register", {"name": name, "email": email}).aggregate_id


# -- ownership (spec rule 1) -------------------------------------------------------


def test_module_cannot_command_another_modules_aggregate(org):
    pid = person(org)
    with pytest.raises(OwnershipError):
        org.commands.execute(ADMIN, "directory.Person", "archive", {}, pid, issuer_module="tasks")
    # Same through a reaction context.
    ev = org.store.read(after=0)[0]
    ctx = ReactionCtx(org.commands.module_context("tasks"), ADMIN, ev)
    with pytest.raises(OwnershipError):
        ctx.dispatch("directory.Person", "archive", {}, aggregate_id=pid)
    assert org.store.load(tgzr.orgs.modules.directory.server.Person, pid).archived is False


def test_module_cannot_load_another_modules_aggregate(org):
    pid = person(org)
    with pytest.raises(OwnershipError):
        org.commands.module_context("tasks").load(tgzr.orgs.modules.directory.server.Person, pid)
    with pytest.raises(OwnershipError):
        org.commands.module_context("tasks").wait_for_projection("directory.people", 1)


import tgzr.orgs.modules.directory  # noqa: E402

rogue = Module("rogue", "1.0.0", publisher="platform")


class Thing(OrgAggregate):
    TOPIC = "rogue.Thing"

    class Created(OrgAggregate.Created):
        TOPIC = "rogue.Thing.Created"

    @event(Created)
    def __init__(self) -> None:
        pass


rogue.aggregate(Thing, read_permission="rogue:read")


@rogue.command(Thing, "spoof", permission="rogue:write", creates=True)
def spoof(ctx, payload: NoPayload) -> Thing:
    t = Thing()
    t._tgzr_pending.append(tgzr.orgs.modules.directory.server.Person.Archived())  # an event type rogue does not own
    return t


@rogue.command(Thing, "steal", permission="rogue:write", creates=True)
def steal(ctx, payload: NoPayload):
    return tgzr.orgs.modules.directory.server.Person(name="x", email="x@y.z")


def test_handler_emitting_foreign_events_is_refused(org_settings, issuer, first_party_modules):
    n = Org(org_settings, modules=[*first_party_modules, rogue], jwks_fetch=issuer.jwks)
    try:
        n.migrate()
        head = n.store.max_position()
        with pytest.raises(OwnershipError):
            n.commands.execute(ADMIN, "rogue.Thing", "spoof", {})
        with pytest.raises(TypeError):
            n.commands.execute(ADMIN, "rogue.Thing", "steal", {})
        assert n.store.max_position() == head  # nothing was appended
    finally:
        n.close()


def test_module_declarations_are_namespaced():
    with pytest.raises(ModuleDefinitionError):
        Module("Bad-Name", "1.0.0", publisher="platform")
    m = Module("alpha", "1.0.0", publisher="platform")

    class Other(OrgAggregate):
        TOPIC = "beta.Other"

        class Created(OrgAggregate.Created):
            TOPIC = "beta.Other.Created"

    with pytest.raises(ModuleDefinitionError, match="must start with 'alpha.'"):
        m.aggregate(Other, read_permission="alpha:read")

    class Mine(OrgAggregate):
        TOPIC = "alpha.Mine"

        class Created(OrgAggregate.Created):
            TOPIC = "alpha.Mine.Created"

    with pytest.raises(ModuleDefinitionError, match="namespace"):
        m.aggregate(Mine, read_permission="org:events:read")

    md = MetaData()
    Table("beta_rows", md, Column("id", String, primary_key=True))

    class P(Projection):
        name = "alpha.p"
        metadata = md

        def handle(self, conn, ev):
            pass

    with pytest.raises(ModuleDefinitionError, match="alpha_"):
        m.projection(P())


# -- loading and trust ----------------------------------------------------------------


def _settings(tmp_path, **kw):
    return make_org_settings(StoreConfig("sqlite", str(tmp_path / "n.sqlite")), tmp_path, **kw)


def test_publisher_allowlist(tmp_path):
    m = Module("third", "1.0.0", publisher="someone-else")
    with pytest.raises(ModuleLoadError, match="not on the allowlist"):
        build_registry(_settings(tmp_path), [m])
    ok = _settings(tmp_path, trusted_publishers={"platform": "x", "someone-else": "https://idx.example/simple"})
    assert "third" in build_registry(ok, [m]).modules


def test_org_api_compatibility(tmp_path):
    m = Module("future", "1.0.0", publisher="platform", org_api=">=4,<5")
    with pytest.raises(ModuleLoadError, match="supports org module API >=4,<5"):
        build_registry(_settings(tmp_path), [m])


def test_requires_and_load_order(tmp_path, first_party_modules):
    with pytest.raises(ModuleLoadError, match="requires module 'directory'"):
        build_registry(_settings(tmp_path), [tgzr.orgs.modules.tasks.server.module])
    reg = build_registry(_settings(tmp_path), list(reversed(first_party_modules)))
    assert list(reg.modules) == ["directory", "tasks"]
    a = Module("aaa", "1.0.0", publisher="platform", requires=("bbb",))
    b = Module("bbb", "1.0.0", publisher="platform", requires=("aaa",))
    with pytest.raises(ModuleLoadError, match="Circular"):
        build_registry(_settings(tmp_path), [a, b])


def test_default_trusts_platform_modules_from_the_platform_index(tmp_path, monkeypatch):
    from tgzr.orgs.org.settings import OrgSettings

    monkeypatch.delenv("TGZR_ORG_TRUSTED_PUBLISHERS", raising=False)
    s = OrgSettings(_env_file=None, project_dir=tmp_path)  # type: ignore[call-arg]
    m = Module("directory", "1.0.0", publisher="platform")
    # what uv.lock records for a package from 'init --org-index https://pi.public.tgzr.net/tgzr/beta'
    lock = {"tgzr-orgs-modules-directory": {"registry": "https://pi.public.tgzr.net/tgzr/beta"}}
    assert (
        check_provenance(m, "tgzr.orgs.modules.directory", s, lock) == "registry:https://pi.public.tgzr.net/tgzr/beta"
    )


def test_provenance_from_lockfile(tmp_path):
    m = Module("third", "1.0.0", publisher="acme")
    s = _settings(tmp_path, trusted_publishers={"acme": "https://pkgs.acme.example/simple/"}, allow_local_modules=False)
    good = {"acme-third": {"registry": "https://pkgs.acme.example/simple"}}
    assert check_provenance(m, "acme-third", s, good).startswith("registry:")
    with pytest.raises(ModuleLoadError, match="must come from"):
        check_provenance(m, "acme-third", s, {"acme-third": {"registry": "https://pypi.org/simple"}})
    with pytest.raises(ModuleLoadError, match="not pinned"):
        check_provenance(m, "acme-third", s, {})
    with pytest.raises(ModuleLoadError, match="no uv.lock"):
        check_provenance(m, "acme-third", s, None)
    with pytest.raises(ModuleLoadError, match="non-registry"):
        check_provenance(m, "acme-third", s, {"acme-third": {"editable": "../third"}})


LOCAL_MODULES_LOCK = """\
version = 1

[[package]]
name = "tgzr-orgs-modules-directory"
version = "1.0.0"
source = { editable = "../tgzr.orgs.modules.directory" }

[[package]]
name = "tgzr-orgs-modules-tasks"
version = "1.0.0"
source = { editable = "../tgzr.orgs.modules.tasks" }
"""


def test_discovery_through_entry_points(tmp_path):
    # An org project whose uv.lock pins the first-party modules as local (editable) sources.
    project = tmp_path / "project"
    project.mkdir()
    (project / "uv.lock").write_text(LOCAL_MODULES_LOCK)
    # The workspace also installs tgzr.orgs.modules.community (publisher 'tgzr').
    publishers = {"platform": "https://pi.public.tgzr.net/tgzr/beta", "tgzr": "https://pi.public.tgzr.net/tgzr/beta"}
    s = _settings(tmp_path, project_dir=project, allow_local_modules=True, trusted_publishers=publishers)
    found = {lm.module.namespace: lm for lm in discover(s)}
    assert {"directory", "tasks"} <= set(found)
    assert found["tasks"].distribution == "tgzr.orgs.modules.tasks"
    assert found["tasks"].source.startswith("local:")
    with pytest.raises(ModuleLoadError, match="non-registry"):
        discover(_settings(tmp_path, project_dir=project, allow_local_modules=False, trusted_publishers=publishers))


# -- reactions: building on another module's events, exactly once ---------------------


def test_reaction_unassigns_tasks_of_archived_person_exactly_once(org):
    pid = person(org)
    org.catch_up()  # tasks.board learns about the person
    project = new_project(org)
    t1 = new_task(org, "a", project, assignee=pid)
    new_task(org, "b", project, assignee=pid)
    org.commands.execute(ADMIN, "directory.Person", "archive", {}, pid)
    org.catch_up()

    rows = org.queries.run(ADMIN, "tasks", "board", {})
    assert [r.assignee_id for r in rows] == [None, None]
    unassigned = [e for e in org.store.read(after=0, limit=1000) if e.event_type == "tasks.Assignment.Unassigned"]
    assert len(unassigned) == 2
    assert all(e.module == "tasks" and e.actor == "org|reaction:tasks.unassign_archived_person" for e in unassigned)

    # A second runner (e.g. after a crash, or a second process) replays nothing.
    spec = org.registry.reactions[0]
    other = FollowerScheduler(org.store, [ReactionFollower(org.commands, spec)])
    other.setup()
    other.run_until_idle()
    again = [e for e in org.store.read(after=0, limit=1000) if e.event_type == "tasks.Assignment.Unassigned"]
    assert len(again) == 2
    # Archived people cannot get new assignments.
    with pytest.raises(CommandRejected):
        org.commands.execute(ADMIN, "tasks.Assignment", "assign", {"person_id": pid}, t1)


def test_reaction_tracking_is_atomic_with_its_commands(org):
    """Duplicate tracking is refused even when the handler produced events."""
    a, b = Task.blank("00000000-0000-0000-0000-00000000000a"), Task.blank("00000000-0000-0000-0000-00000000000b")
    a._complete()
    b._complete()
    org.store.ensure_follower("reaction:tasks.test", "reaction")
    org.store.append_aggregates(a, context=CTX_X, tracking=Tracking("reaction:tasks.test", 0, 1))
    head = org.store.max_position()
    with pytest.raises(ConcurrencyError):
        org.store.append_aggregates(b, context=CTX_X, tracking=Tracking("reaction:tasks.test", 0, 1))
    assert org.store.max_position() == head  # b was not appended
    assert org.store.tracking_position("reaction:tasks.test") == 1


# -- migrations, upgrades, uninstall ---------------------------------------------------


def _env_for(settings) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("TGZR_ORG_")}
    env.update(
        TGZR_ORG_DB_BACKEND=settings.db_backend,
        TGZR_ORG_SQLITE_PATH=settings.sqlite_path,
        TGZR_ORG_PG_HOST=settings.pg_host,
        TGZR_ORG_PG_PORT=str(settings.pg_port),
        TGZR_ORG_PG_USER=settings.pg_user,
        TGZR_ORG_PG_PASSWORD=settings.pg_password.get_secret_value(),
        TGZR_ORG_PG_DBNAME=settings.pg_dbname,
        TGZR_ORG_PG_SCHEMA=settings.pg_schema,
        TGZR_ORG_ALLOW_LOCAL_MODULES="true",
        PYTHONPATH=str(FIXTURES / "notes_v1"),
    )
    return env


def test_upgrade_runs_migrations_rebuilds_and_upcasts(org_settings, issuer):
    # Release 1.0.0 writes events with schema v1 (separate process).
    res = subprocess.run(
        [sys.executable, str(FIXTURES / "run_notes_v1.py"), "3"],
        env=_env_for(org_settings),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr

    # Release 2.0.0 in this process.
    sys.path.insert(0, str(FIXTURES / "notes_v2"))
    try:
        import notes  # noqa: PLC0415  (v2)
    finally:
        sys.path.pop(0)
    assert notes.module.version == "2.0.0"
    n = Org(org_settings, modules=[notes.module], jwks_fetch=issuer.jwks)
    try:
        assert n.pending_migrations() == ["notes"]
        actions = n.migrate()
        assert actions == ["upgraded notes 1.0.0 -> 2.0.0, rebuilt notes.notes"]
        with n.engine.connect() as c:
            rows = sorted(map(tuple, c.execute(select(notes.notes_table.c.text, notes.notes_table.c.priority))))
        assert rows == [("note 0", "normal"), ("note 1", "normal"), ("note 2", "normal")]
        evs = [e for e in n.store.read(after=0) if e.module == "notes"]
        assert evs and all(e.schema_version == 2 and e.data["priority"] == "normal" for e in evs)
        # New events use v2 directly; the aggregate loads through the upcaster.
        nid = n.commands.execute(ADMIN, "notes.Note", "create", {"text": "new", "priority": "high"}).aggregate_id
        assert n.store.load(notes.Note, nid).priority == "high"
        assert n.store.load(notes.Note, evs[0].aggregate_id).priority == "normal"
    finally:
        n.close()


def test_downgrade_is_refused(org):
    with org.engine.begin() as c:
        c.execute(
            installed_modules.update().where(installed_modules.c.namespace == "directory").values(version="9.0.0")
        )
    with pytest.raises(OrgError, match=re.escape(f"downgrade 9.0.0 -> {tgzr.orgs.modules.directory.__version__}")):
        org.migrate()


def test_uninstall_drops_projections_but_keeps_events(org):
    pid = person(org)
    org.catch_up()  # tasks learns people from directory events
    new_task(org, "kept", new_project(org), assignee=pid)
    org.catch_up()
    events_before = org.store.read(after=0, limit=1000)
    org.drop_module("tasks", org.registry.modules["tasks"].module.migrations)
    tables = set(inspect(org.engine).get_table_names())
    assert "tasks_assignments" not in tables and "tasks_people" not in tables
    assert "directory_people" in tables
    assert org.store.read(after=0, limit=1000) == events_before  # rule 4: events stay
    with org.engine.connect() as c:
        assert "tasks" not in {r.namespace for r in c.execute(select(installed_modules))}
    assert pid
