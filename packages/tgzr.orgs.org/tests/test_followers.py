"""M1 at the org level: followers in /health, the followers and schemas CLI,
an idle org's CPU (event-store.md "Tests", milestones.md M1)."""

from __future__ import annotations

import json
import time

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from org_conftest import bearer, make_org_settings
from sqlalchemy import Column, MetaData, String, Table, insert
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.cli import main
from tgzr.orgs.org.modules import Module, NoPayload, OrgAggregate, Projection, event
from tgzr.orgs.org.org import Org

ADMIN = system_principal("test")

# -- a module with a projection and a reaction that fail on demand ----------------

poison = Module(namespace="poison", version="1.0.0", publisher="platform")
FAIL = {"projection": False, "reaction": False}


class Pill(OrgAggregate):
    TOPIC = "poison.Pill"

    class Swallowed(OrgAggregate.Created):
        TOPIC = "poison.Pill.Swallowed"
        label: str

    class Noted(OrgAggregate.Created):
        TOPIC = "poison.Pill.Noted"
        source: str

    @event(Swallowed)
    def __init__(self, label: str) -> None:
        self.label = label


class Note(OrgAggregate):
    TOPIC = "poison.Note"

    class Written(OrgAggregate.Created):
        TOPIC = "poison.Note.Written"
        source: str

    @event(Written)
    def __init__(self, source: str) -> None:
        self.source = source


poison.aggregate(Pill, read_permission="poison:read")
poison.aggregate(Note, read_permission="poison:read")


class SwallowPayload(NoPayload):
    label: str


@poison.command(Pill, "swallow", permission="poison:write", creates=True)
def swallow(ctx, payload: SwallowPayload) -> Pill:
    return Pill(label=payload.label)


@poison.command(Note, "write", permission="poison:write", creates=True)
def write(ctx, payload: SwallowPayload) -> Note:
    return Note(source=payload.label)


md = MetaData()
pills = Table("poison_pills", md, Column("id", String(36), primary_key=True), Column("label", String))


class PillsView(Projection):
    name = "poison.pills"
    metadata = md
    event_types = frozenset({"poison.Pill.Swallowed"})

    def handle(self, conn, ev) -> None:
        if FAIL["projection"] and ev.data["label"] == "bad":
            raise RuntimeError("poisoned projection")
        conn.execute(insert(pills).values(id=ev.aggregate_id, label=ev.data["label"]))


poison.projection(PillsView())


@poison.reaction("poison.Pill.Swallowed")
def note_it(ctx, ev) -> None:
    if FAIL["reaction"] and ev.data["label"] == "bad":
        raise RuntimeError("poisoned reaction")
    ctx.dispatch("poison.Note", "write", {"label": ev.data["label"]})


@pytest.fixture
def porg(config, tmp_path, issuer):
    FAIL.update(projection=False, reaction=False)
    settings = make_org_settings(config, tmp_path, admin_email=None)
    n = Org(settings, modules=[poison], jwks_fetch=issuer.jwks)
    n.migrate()
    n.followers.backoff_base = 0.001
    yield n
    n.close()


def swallow_pill(org: Org, label: str) -> None:
    org.commands.execute(ADMIN, "poison.Pill", "swallow", {"label": label})


def test_health_reports_followers_and_turns_degraded(porg):
    swallow_pill(porg, "good")
    porg.catch_up()
    h = porg.health()
    assert h["status"] == "ok" and h["database"] == "ok" and h["dead_letters"] == 0
    assert h["followers"]["poison.pills"]["lag"] == 0
    assert h["followers"]["reaction:poison.note_it"]["kind"] == "reaction"

    FAIL.update(projection=True, reaction=True)
    swallow_pill(porg, "bad")
    porg.catch_up()
    h = porg.health()
    assert h["status"] == "degraded"
    assert h["followers"]["poison.pills"]["status"] == "halted"  # projections halt
    assert "poisoned projection" in h["errors"]["poison.pills"]
    assert h["dead_letters"] == 1  # the reaction parked the event and went on
    assert h["followers"]["reaction:poison.note_it"]["status"] == "running"


def test_health_endpoint_is_public(porg):
    with TestClient(create_app(porg)) as client:
        body = client.get("/health").json()
    assert body["status"] == "ok" and "followers" in body and "dead_letters" in body


def _cli_env(monkeypatch, org: Org) -> None:
    s = org.settings
    for k, v in {
        "TGZR_ORG_NAME": s.name,
        "TGZR_ORG_DB_BACKEND": s.db_backend,
        "TGZR_ORG_SQLITE_PATH": s.sqlite_path,
        "TGZR_ORG_OIDC_ISSUER": s.oidc_issuer,
        "TGZR_ORG_MASTER_KEY": s.master_key.get_secret_value() if s.master_key else "",
    }.items():
        monkeypatch.setenv(k, v)


def test_followers_cli_skip_and_retry(porg, monkeypatch, tmp_path):
    if porg.settings.db_backend != "sqlite":
        pytest.skip("the CLI test drives a SQLite org")
    FAIL.update(projection=True, reaction=True)
    swallow_pill(porg, "bad")
    porg.catch_up()
    FAIL.update(projection=False, reaction=False)
    # The CLI builds its own Org: it must know the poison module.
    monkeypatch.setattr("tgzr.orgs.org.cli._org", lambda **kw: Org(porg.settings, modules=[poison]))
    runner = CliRunner()
    out = runner.invoke(main, ["followers", "list"])
    assert out.exit_code == 0, out.output
    assert "poison.pills" in out.output and "halted" in out.output and "dead letters waiting: 1" in out.output
    out = runner.invoke(main, ["followers", "dead-letters"])
    dl_id = int(out.output.split()[0].lstrip("#"))
    assert runner.invoke(main, ["followers", "retry", str(dl_id)]).exit_code == 0
    assert runner.invoke(main, ["followers", "retry", str(dl_id)]).exit_code == 0  # harmless twice
    out = runner.invoke(main, ["followers", "skip", "poison.pills"])
    assert out.exit_code == 0, out.output
    fresh = Org(porg.settings, modules=[poison])
    try:
        fresh.catch_up()
        notes = [e for e in fresh.store.read(after=0, limit=100) if e.event_type == "poison.Note.Written"]
        assert len(notes) == 1  # the retried reaction appended once
        assert fresh.health()["dead_letters"] == 0
        assert fresh.followers.status()["poison.pills"]["status"] == "running"
    finally:
        fresh.close()


def test_schemas_cli_exports_and_checks(tmp_path, monkeypatch):
    import tgzr.orgs.org.event_schemas as es

    monkeypatch.setattr(es, "package_dir", lambda m: tmp_path / m.namespace)
    monkeypatch.setattr(es, "find_modules", lambda names=(): [poison])
    runner = CliRunner()
    assert "schema problems" in runner.invoke(main, ["schemas", "check"]).output
    out = runner.invoke(main, ["schemas", "export"])
    assert out.exit_code == 0 and "poison.Pill.Swallowed" in out.output
    assert runner.invoke(main, ["schemas", "check"]).exit_code == 0
    # An incompatible change without a class_version bump is refused.
    path = tmp_path / "poison" / "schemas" / "events" / "poison.Pill.Swallowed" / "v1.json"
    schema = json.loads(path.read_text())
    schema["properties"]["label"]["type"] = "integer"
    path.write_text(json.dumps(schema))
    out = runner.invoke(main, ["schemas", "check"])
    assert out.exit_code != 0 and "bump class_version" in out.output


@pytest.mark.slow
def test_an_idle_started_org_stays_under_one_percent_cpu(porg):
    swallow_pill(porg, "warm")
    porg.start()
    porg.catch_up()
    time.sleep(1.0)  # settle
    t0, c0 = time.monotonic(), time.process_time()
    time.sleep(5.0)
    cpu = (time.process_time() - c0) / (time.monotonic() - t0)
    assert cpu < 0.01, f"idle org used {cpu:.1%} CPU"


def test_bearer_helper_is_importable():
    assert bearer("x") == {"Authorization": "Bearer x"}
