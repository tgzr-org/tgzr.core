"""Reactor hosts enrolled by a human login and supervised reactors' tokens (V3-D55)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from org_conftest import ISSUER, member_token
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import AuthError, system_principal
from tgzr.orgs.org.service_tokens import ORG_ISSUER, hash_secret, new_client_id, new_secret

A = system_principal("test")


def _service(org) -> str:
    cid = new_client_id()
    sid = org.commands.execute(
        A, "org.Service", "register", {"name": "bridge", "issuer": ORG_ISSUER, "client_id": cid, "roles": []}
    ).aggregate_id
    org.commands.execute(A, "org.Service", "issue_credential", {"secret_hash": hash_secret(new_secret())}, sid)
    org.catch_up()
    return sid


def _declare(org, sid, name="bridge", placement="lan") -> str:
    payload = {
        "name": name,
        "package": "acme.bridge",
        "version": "1.0",
        "publisher": "platform",
        "service_id": sid,
        "placement": placement,
    }
    return org.commands.execute(A, "org.Reactor", "declare", payload).aggregate_id


@pytest.fixture
def farm(org, issuer):
    org.seed_access()
    ben = member_token(org, issuer, "ben", "member")
    member_token(org, issuer, "cy", "member")
    org.commands.execute(
        A, "access.Tuple", "grant", {"object": "org:self", "relation": "reactor_host", "subject": f"user:{ISSUER}|ben"}
    )
    sid = _service(org)
    rid = _declare(org, sid)
    _declare(org, sid, name="cloud", placement="external")
    org.catch_up()
    org.service_book.refresh()
    with TestClient(create_app(org)) as http:
        yield http, ben, issuer.token(sub="cy"), rid


def _enroll(http, token, name="render-01"):
    return http.post("/hosts/enroll", json={"name": name}, headers={"Authorization": f"Bearer {token}"})


def test_a_reactor_host_person_enrolls_a_machine(farm, org):
    http, ben, cy, _ = farm
    assert _enroll(http, cy).status_code == 403  # no org:self#reactor_host
    r = _enroll(http, ben)
    assert r.status_code == 200, r.text
    host = r.json()
    assert host["name"] == "render-01" and len(host["secret"]) > 30
    assert _enroll(http, ben).status_code == 400  # the name is taken
    org.catch_up()
    [row] = org.queries.run(A, "org", "hosts", {})
    assert row.enrolled_by == f"{ISSUER}|ben"


def test_an_enrolled_host_gets_tokens_for_its_lan_reactors_only(farm, org):
    http, ben, _, _ = farm
    host = _enroll(http, ben).json()
    creds = (host["host_id"], host["secret"])
    assert [r["name"] for r in http.get("/hosts/me/reactors", auth=creds).json()] == ["bridge"]
    assert http.get("/hosts/me/reactors", auth=(host["host_id"], "wrong")).status_code == 401
    r = http.post("/reactors/bridge/token", auth=creds)
    assert r.status_code == 200, r.text
    p = org.authenticator.authenticate(r.json()["access_token"])
    assert p.kind == "service" and p.app == "reactor:bridge@render-01"
    assert http.post("/reactors/cloud/token", auth=creds).status_code == 403  # placement external


def test_removing_the_host_or_the_reactor_cuts_it_off_at_once(farm, org):
    http, ben, _, rid = farm
    host = _enroll(http, ben).json()
    creds = (host["host_id"], host["secret"])
    token = http.post("/reactors/bridge/token", auth=creds).json()["access_token"]
    org.commands.execute(A, "org.Reactor", "remove", {}, rid)
    org.catch_up()
    with pytest.raises(AuthError, match="no longer declared"):
        org.authenticator.authenticate(token)
    sid = _service(org)
    _declare(org, sid, name="bridge2")
    org.catch_up()
    org.service_book.refresh()
    token2 = http.post("/reactors/bridge2/token", auth=creds).json()["access_token"]
    org.commands.execute(A, "org.Host", "remove", {}, host["host_id"])
    org.catch_up()
    with pytest.raises(AuthError, match="was removed"):
        org.authenticator.authenticate(token2)
    assert http.post("/reactors/bridge2/token", auth=creds).status_code == 401


def test_a_supervised_reactor_runs_on_an_enrolled_host_end_to_end(org, issuer, live_org, tmp_path):
    """V3-D55, lan placement end to end: a member enrolls the machine, the supervisor runs the
    real example reactor with a token file (no secret), and the org sees it online."""
    import sys
    import time
    import urllib.parse

    import httpx
    from tgzr.orgs.connect.supervisor import Supervised, Supervisor

    org.seed_access()
    org.seed_entity_types()
    project = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
    ben = member_token(org, issuer, "ben", "member")
    org.commands.execute(
        A, "access.Tuple", "grant", {"object": "org:self", "relation": "reactor_host", "subject": f"user:{ISSUER}|ben"}
    )
    sid = _service(org)
    _declare(org, sid, name="example")
    org.catch_up()
    org.service_book.refresh()

    r = httpx.post(f"{live_org}/hosts/enroll", json={"name": "render-01"}, headers={"Authorization": f"Bearer {ben}"})
    assert r.status_code == 200, r.text
    host = r.json()
    http = httpx.Client(timeout=30, auth=(host["host_id"], host["secret"]))

    def list_reactors():
        return [
            Supervised(x["name"], x["package"], x["version"], x["script"])
            for x in http.get(f"{live_org}/hosts/me/reactors").json()
        ]

    def mint(name):
        body = http.post(f"{live_org}/reactors/{urllib.parse.quote(name)}/token").json()
        return body["access_token"], float(body["expires_in"])

    code = "from tgzr.orgs.reactors.example.cli import main; main(['run'])"
    sup = Supervisor(
        live_org,
        list_reactors,
        mint,
        tmp_path,
        command=lambda spec: [sys.executable, "-c", code],
        env={"TGZR_REACTOR_ONBOARDING_PROJECT": project, "TGZR_REACTOR_HEARTBEAT_SECONDS": "1"},
    )
    try:
        sup.step()
        deadline = time.monotonic() + 60
        online = False
        while time.monotonic() < deadline and not online:
            rows = {x.name: x for x in org.queries.run(A, "org", "reactors", {})}
            online = rows["example"].online
            time.sleep(0.5)
        log = (tmp_path / "example" / "output.log").read_text(errors="replace")
        assert online, log[-3000:]
        assert sup.running["example"].popen.poll() is None, log[-3000:]
    finally:
        for running in sup.running.values():
            sup._stop(running)


# -- the farm's DCC catalog (V3-D57) -------------------------------------------------------------

BLENDER = {
    "name": "blender",
    "version": "5.3.0",
    "python_version": "3.13",
    "python_platform": "x86_64-unknown-linux-gnu",
    "provided": {"packaging": "25.0", "numpy": "2.3.4"},
}


def test_an_enrolled_host_reports_its_dccs_and_the_org_keeps_a_catalog(farm, org):
    http, ben, _, _ = farm
    host = _enroll(http, ben).json()
    creds = (host["host_id"], host["secret"])
    r = http.post("/hosts/me/dccs", json={"dccs": [BLENDER, BLENDER]}, auth=creds)  # one per version
    assert r.status_code == 200 and r.json() == {"host": "render-01", "dccs": 1, "changed": True}, r.text
    assert http.post("/hosts/me/dccs", json={"dccs": [BLENDER]}, auth=creds).json()["changed"] is False
    org.catch_up()
    [row] = org.queries.run(A, "org", "host_dccs", {"dcc": "blender"})
    assert (row.host, row.version, row.python_version, row.provided["packaging"]) == (
        "render-01",
        "5.3.0",
        "3.13",
        "25.0",
    )
    assert http.post("/hosts/me/dccs", json={"dccs": []}, auth=(host["host_id"], "wrong")).status_code == 401
    org.commands.execute(A, "org.Host", "remove", {}, host["host_id"])
    org.catch_up()
    assert org.queries.run(A, "org", "host_dccs", {}) == []  # a removed host's DCCs leave the catalog
    assert http.post("/hosts/me/dccs", json={"dccs": [BLENDER]}, auth=creds).status_code == 401


def test_a_farm_dcc_environment_resolves_from_the_catalog_without_a_dcc(farm, org):
    """An orchestrator (no DCC, no desktop) asks for a dcc:blender lock for the farm: the org
    resolves it with the Blender 5.3.0 a host reported, its Python target and bundled packages."""
    from test_environments import FakeResolver
    from tgzr.orgs.org.modules import CommandRejected

    http, ben, _, _ = farm
    resolver = FakeResolver()
    org.environments.resolver = resolver
    org.seed_entity_types()
    px = org.commands.execute(A, "entities.Entity", "create", {"type": "project", "code": "PX"}).aggregate_id
    spec = {"ops": [{"op": "add", "requirement": "studio-tool"}]}
    org.commands.execute(A, "environments.Spec", "set", {"entity_id": px, "profile": "dcc:blender", "spec": spec})
    org.catch_up()
    host = _enroll(http, ben).json()
    http.post("/hosts/me/dccs", json={"dccs": [BLENDER]}, auth=(host["host_id"], host["secret"]))
    params = {"entity_id": px, "profile": "dcc:blender", "dcc_version": "5.3.0", "farm": True}
    answer = org.queries.run(A, "environments", "context", params)
    assert answer.lock_hash and answer.target.python_version == "3.13"
    call = resolver.calls[-1]
    assert call["provided"] == BLENDER["provided"] and call["target"].python_platform == "x86_64-unknown-linux-gnu"
    with pytest.raises(CommandRejected, match=r"no enrolled host reported blender 4\.2\.0: the farm has 5\.3\.0"):
        org.queries.run(A, "environments", "context", {**params, "dcc_version": "4.2.0"})
    with pytest.raises(Exception, match="dcc_version"):
        org.queries.run(A, "environments", "context", {"entity_id": px, "profile": "dcc:blender", "farm": True})


def test_a_host_gets_the_org_root_launchers_lock_for_its_target(farm, org):
    """V3-D60: the farm host's agent probes its DCCs with the org root's `launchers`
    environment, resolved for the host's own Python."""
    from test_environments import FakeResolver

    http, ben, _, _ = farm
    resolver = FakeResolver()
    org.environments.resolver = resolver
    spec = {"ops": [{"op": "add", "requirement": "tgzr.dcc.blender"}]}
    org.commands.execute(A, "environments.Spec", "set", {"entity_id": None, "profile": "launchers", "spec": spec})
    org.catch_up()
    host = _enroll(http, ben).json()
    creds = (host["host_id"], host["secret"])
    target = {"python_version": "3.12", "python_platform": "x86_64-unknown-linux-gnu"}
    r = http.post("/hosts/me/launchers", json=target, auth=creds)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["lock_hash"] and body["error"] is None
    assert "tgzr-dcc-blender==1.0" in body["lock_text"] and body["lock_text"].startswith("# target: 3.12 x86_64")
    assert resolver.calls[-1]["requirements"] == ["tgzr-dcc-blender"]
    assert http.post("/hosts/me/launchers", json=target, auth=(host["host_id"], "wrong")).status_code == 401
