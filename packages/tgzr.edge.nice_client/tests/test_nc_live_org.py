"""The client against a live org: user documents over the envelope API with
the SSE push, the access builtin, edge_requirements."""

from __future__ import annotations

import pytest
from nc_helpers import client_runtime, wait_until
from nc_live import *  # noqa: F403
from org_conftest import ISSUER
from pydantic import BaseModel
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.ui import prepare
from tgzr.orgs.contract.builtins import access, entities


class Prefs(BaseModel):
    sort: str = "date"


def machine(url, token, tmp_path, name):
    app = NiceApp("notes")
    prefs = app.document("prefs", Prefs)
    rt = client_runtime(url, token, plugins=[app], home=tmp_path / name)
    prepare(rt)
    return rt, prefs


def test_user_documents_sync_and_live_push(nc_live, issuer, tmp_path):
    url, _ids = nc_live
    token = issuer.token(sub="alice")
    a, prefs_a = machine(url, token, tmp_path, "a")
    b, prefs_b = machine(url, token, tmp_path, "b")
    changes: list[Prefs] = []
    prefs_b.on_change(changes.append)
    assert b.session is not None and b.session.signed_in()  # starts b's push
    wait_until(lambda: b.document_push is not None and b.document_push.connected)

    prefs_a.save(Prefs(sort="title"))
    report = a.document_sync.run()  # type: ignore[union-attr]
    assert report.ok and report.pushed == [("notes", "prefs")]
    # b never asks: the org's event reaches it over SSE, and its sync pulls the document
    wait_until(lambda: prefs_b.load().sort == "title", timeout=10)
    wait_until(lambda: changes and changes[-1].sort == "title")
    assert b.document_push.received >= 1  # type: ignore[union-attr]
    b.document_push.stop()  # type: ignore[union-attr]
    a.document_sync.cancel()  # type: ignore[union-attr]
    b.document_sync.cancel()  # type: ignore[union-attr]


def test_the_org_wins_conflicts(nc_live, issuer, tmp_path):
    url, _ = nc_live
    token = issuer.token(sub="alice")
    a, prefs_a = machine(url, token, tmp_path, "a")
    b, prefs_b = machine(url, token, tmp_path, "b")
    prefs_a.save(Prefs(sort="title"))
    a.document_sync.run()  # type: ignore[union-attr]
    b.document_sync.run()  # type: ignore[union-attr]
    prefs_a.save(Prefs(sort="size"))
    prefs_b.save(Prefs(sort="author"))
    a.document_sync.run()  # type: ignore[union-attr]
    # the list b reads catches up with a's write (eventual): then the org's revision replaces b's change
    wait_until(lambda: (b.document_sync.run(), prefs_b.load().sort == "size")[1])  # type: ignore[union-attr]


def test_context_entities_are_filtered_by_access(nc_live, issuer):
    url, ids = nc_live
    alice = client_runtime(url, issuer.token(sub="alice")).require_session()
    bob = client_runtime(url, issuer.token(sub="bob")).require_session()
    assert [r.code for r in alice.q(entities.children, {"parent_id": None})] == ["PX"]
    assert bob.q(entities.children, {"parent_id": None}) == []  # bob views nothing yet
    alice.c(access.grant, {"object": f"entity:{ids['PX']}", "relation": "viewer", "subject": f"user:{ISSUER}|bob"})
    wait_until(lambda: [r.code for r in bob.q(entities.children, {"parent_id": None})] == ["PX"])


def test_a_stranger_is_told_an_invitation_is_needed(nc_live, issuer):
    """The agent's call for a first start, by someone who signed in but is not a member."""
    from tgzr.edge.agent.org_api import OrgApi, OrgRefused

    url, _ = nc_live
    token = issuer.token(sub="stranger", extra={"email": "stranger@x.example", "email_verified": True})
    with pytest.raises(OrgRefused) as e:
        OrgApi(lambda _org: token).edge_requirements(url, {"client": "tgzr.edge.nice_client==0"})
    assert e.value.code == "membership_required"
    assert e.value.detail == (
        "stranger@x.example is not a member of this org: ask an org admin to invite stranger@x.example"
    )


def test_ui_environment_check(nc_live, issuer):
    """No module declares edge plugins here: the org's UI lock holds the client alone, and
    a client running another environment is offered the update."""
    url, _ = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), lock_hash="old")
    status = rt.ui_env.check()  # type: ignore[union-attr]
    assert status.org_lock is not None and status.plugins == [] and status.conflicts == []
    assert status.update_available


def test_update_available_compares_lock_hashes():
    from tgzr.edge.nice_client.ui_env import UiStatus

    # The agent took org lock "a" into account and targets "a" (the running one).
    assert not UiStatus(running="a", org_lock="a", agent_org_lock="a", agent_target="a").update_available
    assert UiStatus(running="a", org_lock="b", agent_org_lock="a", agent_target="a").update_available
    # The user's own packages: the agent targets "u", derived from org lock "a".
    assert UiStatus(running="a", org_lock="a", agent_org_lock="a", agent_target="u").update_available
    assert not UiStatus(running="u", org_lock="a", agent_org_lock="a", agent_target="u").update_available
    assert not UiStatus(running="dev", org_lock="b", agent_org_lock="a", agent_target="a").update_available
    assert not UiStatus(running="", org_lock="b", agent_org_lock="a", agent_target="a").update_available


@pytest.mark.parametrize("sub", ["alice"])
def test_module_list(nc_live, issuer, sub):
    url, _ = nc_live
    s = client_runtime(url, issuer.token(sub=sub)).require_session()
    assert "tasks" in [m["namespace"] for m in s.modules()]
    assert s.module("nope") is None


def test_apps_follow_org_events_over_the_one_stream(nc_live, issuer, tmp_path, org):
    """@app.on_org_events (V3-D45): the client's one SSE subscription also carries the apps'
    stream types; a handler gets the events received within its debounce together."""
    from tgzr.orgs.org.auth import system_principal

    url, ids = nc_live
    app = NiceApp("watcher")
    batches: list[list] = []

    @app.on_org_events("entities.Entity", debounce=0.5)
    def changed(events) -> None:
        batches.append(events)

    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[app], home=tmp_path / "w")
    prepare(rt)
    assert rt.session is not None and rt.session.signed_in()  # starts the stream
    wait_until(lambda: rt.document_push is not None and rt.document_push.connected)
    for code in ("T8", "T9"):  # two events close together: one batch
        org.commands.execute(
            system_principal("test"),
            "entities.Entity",
            "create",
            {"type": "task", "code": code, "parent_id": ids["PX"]},
        )
    wait_until(lambda: sum(len(b) for b in batches) >= 2, timeout=10)
    assert {e.stream_type for b in batches for e in b} == {"entities.Entity"}
    assert len(batches) == 1  # debounced together
    rt.document_push.stop()  # type: ignore[union-attr]
    rt.document_sync.cancel()  # type: ignore[union-attr]


async def test_org_suggest_offers_people_groups_and_entities(nc_live, issuer, org):
    """The mention components' suggestions over the live org (V3-D45)."""
    from org_conftest import add_member
    from tgzr.edge.nice_client.mentions import org_resolve, org_suggest
    from tgzr.orgs.org.auth import system_principal

    url, ids = nc_live
    zed = add_member(org, "zed")
    org.commands.execute(
        system_principal("test"),
        "access.Tuple",
        "grant",
        {"object": "group:layout", "relation": "member", "subject": f"user:{ISSUER}|zed"},
    )
    org.catch_up()
    rt = client_runtime(url, issuer.token(sub="alice"))
    suggest = org_suggest(rt.session)
    people = await suggest("people", "ze", None)
    assert ("member", f"member:{zed}", "zed") in [(s.kind, s.id, s.label) for s in people]
    groups = await suggest("people", "lay", None)
    assert [s.id for s in groups if s.kind == "group"] == ["group:layout"]
    assert [s.label for s in await suggest("people", "", "layout")] == ["zed"]
    found = await suggest("entities", "T1", None)
    assert [(s.id, s.label) for s in found] == [(f"entity:{ids['T1']}", "PX / T1")]
    found = await suggest("entities", "px / t1", None)  # a path (V3-D72)
    assert [(s.id, s.label) for s in found] == [(f"entity:{ids['T1']}", "PX / T1")]
    # a field prefilled with ids shows names (an entity: its path); unknown ids stay as they are
    resolved = await org_resolve(rt.session, [f"entity:{ids['T1']}", "group:layout", f"member:{zed}", "member:ghost"])
    assert [(s.kind, s.label) for s in resolved] == [
        ("entity", "PX / T1"),
        ("group", "layout"),
        ("member", "zed"),
        ("member", "ghost"),
    ]
