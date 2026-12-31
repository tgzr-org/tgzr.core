"""Cross-org on the desktop (cross-org.md, M7): the publisher policy of the
managing org (V3-D26) and service connections in the token broker.

Goal 1, scenario 3 (the production org): P's SH010 needs packages from studio
A's publisher. Vendor B's artist's home is managed by B: the build is refused
while B's policy lacks A's publisher, and works once B accepts it (through the
agent's environment store, where every build goes).

Goal 2, scenario 3 (Points): the points client of A's org client gets S's token
without a second sign-in, only because A declares the connection.
"""

from __future__ import annotations

import base64
import json

import pytest
from starlette.testclient import TestClient
from tgzr.edge.agent import AgentClient, AgentError
from tgzr.edge.agent.managed import Connections, ManagedPolicy, Managing, PublisherApprovalNeeded
from tgzr.edge.agent.policy import PolicyRefused
from tgzr.edge.agent.server import build_server
from tgzr.edge.agent.store import BuildRequest
from tgzr.libs.localserver import Principal
from tgzr.orgs.connect import Tokens

STUDIO_INDEX = "https://pkgs.studio-a.example/simple"
LOCK = f"# index: studio-a={STUDIO_INDEX}\nstudio-pipe==1.0 --hash=sha256:00\n"
H = "e5" + "3" * 62
USER = "user-secret-for-tests"


class Policies:
    """The managing org's ``org.publisher_policy`` answers."""

    def __init__(self) -> None:
        self.accepted: dict[str, str] = {"vendorb": "https://pkgs.vendor-b.example/simple"}
        self.calls = 0
        self.offline = False

    def __call__(self, org: str) -> dict:
        self.calls += 1
        if self.offline:
            raise OSError("offline")
        return {"org": "Vendor B", "accepted": dict(self.accepted), "default": False}


def test_goal1_build_refused_until_the_managing_org_accepts_the_publisher(agent, fake_org, builder):
    policies = Policies()
    agent.managing.set("https://vendor-b.example")
    agent.publisher_policy.fetch = policies
    req = BuildRequest(H, LOCK, org=fake_org.url, what="The environment of SH010")
    with pytest.raises(PolicyRefused) as e:
        agent.store.ensure(req)
    msg = str(e.value)
    # The message names the org whose environment it is, the publisher and its index, and who refuses.
    assert "SH010" in msg and fake_org.url in msg
    assert "studio-a" in msg and STUDIO_INDEX in msg
    assert "Vendor B does not accept" in msg and "ask its admin to accept it" in msg
    policies.accepted["studio-a"] = STUDIO_INDEX
    agent.publisher_policy.invalidate()
    assert agent.store.ensure(req).ready


def test_the_first_org_added_manages_the_home_and_a_later_one_never_replaces_it(tmp_path):
    orgs = ["https://vendor-b.example/"]
    managing = Managing(tmp_path / "home", lambda: list(orgs))
    managing.observe(orgs)  # the agent's monitor, while the home has one org
    orgs.insert(0, "https://a-production.example")  # sorts first: must not take over
    managing.observe(orgs)
    assert managing.get() == "https://vendor-b.example"
    # A home with several orgs that never recorded its first one: unmanaged, never guessed.
    legacy = Managing(tmp_path / "legacy", lambda: ["https://a.example", "https://b.example"])
    assert legacy.get() is None
    # One org and nothing recorded: that org, recorded at once.
    single = Managing(tmp_path / "single", lambda: ["https://only.example/"])
    assert single.get() == "https://only.example" and single.file.is_file()


def test_the_managing_orgs_policy_is_cached_offline(tmp_path):
    managing = Managing(tmp_path, lambda: ["https://first.example/"])
    assert managing.get() == "https://first.example"
    policies = Policies()
    policy = ManagedPolicy(tmp_path, managing, policies, ttl=0)
    from tgzr.edge.agent.policy import lock_indexes

    policy.check(lock_indexes("# index: vendorb=https://pkgs.vendor-b.example/simple\n"), org="P", what="SH010")
    policies.offline = True  # the cached policy still answers
    policy.check(lock_indexes("# index: vendorb=https://pkgs.vendor-b.example/simple\n"), org="P", what="SH010")
    with pytest.raises(PolicyRefused):
        policy.check(lock_indexes(LOCK), org="P", what="SH010")
    managing.set(None)
    assert managing.get() is None


def test_an_unmanaged_home_approves_each_new_publisher_once(tmp_path):
    from tgzr.edge.agent.policy import lock_indexes

    managing = Managing(tmp_path, list)
    managing.set(None)
    policy = ManagedPolicy(tmp_path, managing, Policies())
    with pytest.raises(PublisherApprovalNeeded) as e:
        policy.check(lock_indexes(LOCK), org="P", what="SH010")
    assert STUDIO_INDEX in str(e.value) and "tgzr approve" in str(e.value)
    policy.approve(STUDIO_INDEX + "/", "studio-a")
    policy.check(lock_indexes(LOCK), org="P", what="SH010")  # remembered
    assert ManagedPolicy(tmp_path, managing, Policies()).approvals()  # on disk


def test_the_approve_command(tmp_path, monkeypatch):
    from tgzr.edge.agent import cli

    home = tmp_path / "home"
    assert cli.main(["--home-dir", str(home), "approve", STUDIO_INDEX, "--name", "studio-a"]) == 0
    assert ManagedPolicy(home / "agent", Managing(home / "agent", list), dict).approvals() == {
        STUDIO_INDEX.lower(): "studio-a"
    }


def test_the_managed_by_command(tmp_path, capsys):
    from tgzr.edge.agent import cli

    home = tmp_path / "home"
    assert cli.main(["--home-dir", str(home), "managed-by"]) == 0
    assert "not recorded" in capsys.readouterr().out
    assert cli.main(["--home-dir", str(home), "managed-by", "https://studio.example/"]) == 0
    assert (
        Managing(home / "agent", lambda: ["https://a.example", "https://b.example"]).get() == "https://studio.example"
    )
    assert cli.main(["--home-dir", str(home), "managed-by", "none"]) == 0
    assert Managing(home / "agent", lambda: ["https://only.example"]).get() is None  # recorded: unmanaged
    assert "unmanaged" in capsys.readouterr().out


@pytest.fixture
def api(agent):
    server, _ = build_server(agent.home, agent=agent, port=45998, secret=USER)
    http = TestClient(server.config.app, base_url="http://127.0.0.1:45998")
    return AgentClient("http://127.0.0.1:45998", USER, http=http), http


def person_token(subject: str, org: str, issuer: str = "https://id.example") -> str:
    """An access token as a provider makes them (the signature is the orgs' business)."""
    claims = json.dumps({"iss": issuer, "sub": subject, "aud": org}).encode()
    return f"h.{base64.urlsafe_b64encode(claims).rstrip(b'=').decode()}.s"


def test_an_app_never_gets_the_sign_in_of_another_person(api, agent, fake_org):
    """Two people, one home: Ada is signed in to both orgs, then Ben signs in to the studio."""
    from tgzr.edge.agent.client import ServiceConnectionTokens

    client, http = api
    studio, points = fake_org.url, "https://points.example"
    declared = {"connections": [{"org": points, "for_app": "points_client"}]}
    agent.connections = Connections(lambda org: declared if org == studio else {})
    proc = agent.secrets.add(Principal("process", "client:studio", {"org": studio, "client": "1"}))
    tokens = ServiceConnectionTokens(AgentClient(client.url, proc, http=http), points, "points_client")

    def signed_in(org: str, token: str) -> None:
        agent.broker.sign_out(org)
        agent.broker.store.save(org, Tokens(access_token=token, expires_at=9e12))

    def refused() -> str:
        with pytest.raises(AgentError) as e:
            tokens.access_token()
        assert e.value.status == 401
        return e.value.code

    ada = person_token("ada", points)
    signed_in(studio, person_token("ada", studio))
    signed_in(points, ada)
    assert tokens.access_token() == ada
    agent.broker.sign_out(studio)  # nobody uses the studio: its apps get nothing
    assert refused() == "not_signed_in"
    signed_in(studio, person_token("ben", studio))
    assert refused() == "signed_in_as_another"
    assert client.token(points) == ada  # Ada's own sign-in is still there, for the points org itself
    signed_in(points, person_token("ben", points))  # Ben connects
    assert tokens.access_token() == person_token("ben", points)
    # The same id at another provider is someone else; a token that does not say whose it is, too.
    for unknown in (person_token("ben", points, "https://other.example"), "opaque", "a.b.c", "h.e30.s"):
        signed_in(points, unknown)
        assert refused() == "signed_in_as_another"
    signed_in(studio, "opaque"), signed_in(points, "opaque")
    assert refused() == "signed_in_as_another"


def test_goal2_service_connection_hands_the_other_org_token_to_the_declared_app(api, agent, fake_org):
    client, http = api
    studio, points = fake_org.url, "https://points.example"
    points_tok = person_token("ada", points)
    agent.broker.store.save(studio, Tokens(access_token=person_token("ada", studio), expires_at=9e12))
    agent.broker.store.save(points, Tokens(access_token=points_tok, expires_at=9e12))
    declared = {"connections": [{"org": points + "/", "for_app": "points_client"}]}
    agent.connections = Connections(lambda org: declared if org == studio else {})
    proc = agent.secrets.add(Principal("process", "client:studio", {"org": studio, "client": "1"}))
    r = http.get(f"/tokens/{points}?for_app=points_client", headers={"authorization": f"Bearer {proc}"})
    assert r.status_code == 200, r.text
    assert r.json()["access_token"] == points_tok  # the user's own sign-in at S: no second sign-in
    for query in ("", "?for_app=other_app"):
        r = http.get(f"/tokens/{points}{query}", headers={"authorization": f"Bearer {proc}"})
        assert r.status_code == 403 and "declares no service connection" in r.json()["error"]
    # Another process of the same org (a run) never gets it, whatever app it names.
    run = agent.secrets.add(Principal("process", "run-1", {"org": studio}))
    r = http.get(f"/tokens/{points}?for_app=points_client", headers={"authorization": f"Bearer {run}"})
    assert r.status_code == 403 and "only the org client" in r.json()["error"]
    r = http.post(
        "/tokens/invalidate",
        json={"org": points, "for_app": "points_client"},
        headers={"authorization": f"Bearer {run}"},
    )
    assert r.status_code == 403
    # The client API: the app's session on S uses the connection (and may invalidate a refused token).
    from tgzr.edge.agent.client import ServiceConnectionTokens

    tokens = ServiceConnectionTokens(AgentClient(client.url, proc, http=http), points, "points_client")
    assert tokens.access_token() == points_tok
    tokens.invalidate()
    # Signing in to the studio signs in to the orgs its apps use; an app may connect to one itself.
    assert agent.broker.connected_orgs(studio) == [points]
    asked = []
    agent.broker.sign_in = lambda org, connected=True: asked.append((org, connected))
    AgentClient(client.url, proc, http=http).sign_in(points, connected=False)
    AgentClient(client.url, proc, http=http).sign_in(studio)
    client.sign_in(points)  # the user, in the desktop: an org like another
    assert asked == [(points, False), (studio, True), (points, True)]
    # Not signed in to the other org: refused by the broker.
    unknown = "https://unknown.example"
    declared["connections"].append({"org": unknown, "for_app": "points_client"})
    agent.connections = Connections(lambda org: declared if org == studio else {})
    r = http.get(f"/tokens/{unknown}?for_app=points_client", headers={"authorization": f"Bearer {proc}"})
    assert (r.status_code, r.json()["code"]) == (401, "not_signed_in")
    # Unlinked: A no longer declares the connection, S's token is refused at once.
    agent.connections.remember(studio, {"connections": []})
    r = http.get(f"/tokens/{points}?for_app=points_client", headers={"authorization": f"Bearer {proc}"})
    assert r.status_code == 403
    with pytest.raises(AgentError):
        AgentClient(client.url, proc, http=http).token(points)


def test_a_lock_installing_outside_its_indexes_is_refused(agent, fake_org, builder):
    """A partner org serves its locks: only their indexes are vouched for by the policy."""
    from tgzr.edge.agent.policy import lock_other_sources

    direct = (
        f"# index: studio-a={STUDIO_INDEX}\nevil @ https://evil.example/evil-1.0-py3-none-any.whl --hash=sha256:00\n"
    )
    found = f"# index: studio-a={STUDIO_INDEX}\n--find-links https://evil.example/wheels/\nx==1 --hash=sha256:00\n"
    assert lock_other_sources(direct) == ["https://evil.example/evil-1.0-py3-none-any.whl"]
    assert lock_other_sources(found) == ["https://evil.example/wheels/"]
    assert lock_other_sources(LOCK) == []
    policies = Policies()
    policies.accepted["studio-a"] = STUDIO_INDEX  # the index itself is accepted
    agent.managing.set("https://vendor-b.example")
    agent.publisher_policy.fetch = policies
    for i, text in enumerate((direct, found)):
        h = f"e{i}" + "4" * 62
        with pytest.raises(PolicyRefused, match="outside any package index"):
            agent.store.ensure(BuildRequest(h, text, org=fake_org.url))


def test_a_lock_naming_no_index_never_falls_back_to_the_default_index(tmp_path):
    from tgzr.edge.agent.store import UvBuilder

    builder = UvBuilder()
    builder._uv = "uv"
    req = BuildRequest(lock_hash="h" * 64, lock_text="x==1 --hash=sha256:00\n", interpreter="3.12")
    sync = builder.commands(req, tmp_path, [])[-1]
    assert "--no-index" in sync and "--index" not in sync


def test_the_policy_api_shows_and_sets_the_managing_org_and_approvals(api, agent, fake_org):
    client, http = api
    policies = Policies()
    agent.publisher_policy.fetch = policies
    first = client.policy()
    assert set(first) >= {"managed_by", "recorded", "approvals", "accepted"}
    client.set_managed_by("https://vendor-b.example")
    p = client.policy()
    assert p["managed_by"] == "https://vendor-b.example" and p["recorded"] is True
    assert p["accepted"] == policies.accepted
    client.approve("https://pi.example/simple", "pi")
    assert client.policy()["approvals"] == {"https://pi.example/simple": "pi"}
    assert client.revoke_approval("https://pi.example/simple") == {"revoked": True}
    assert client.policy()["approvals"] == {}
    client.set_managed_by(None)
    p = client.policy()
    assert p["managed_by"] is None and p["recorded"] is True and p["accepted"] is None
    # Only the desktop user may change it: a spawned process is refused.
    proc = agent.secrets.add(Principal("process", "run-1", {"org": fake_org.url}))
    r = http.post("/policy/managed-by", json={"org": None}, headers={"authorization": f"Bearer {proc}"})
    assert r.status_code == 403


def test_every_missing_index_is_named_at_once(tmp_path):
    from tgzr.edge.agent.policy import lock_indexes

    managing = Managing(tmp_path, list)
    managing.set(None)
    policy = ManagedPolicy(tmp_path, managing, Policies())
    two = lock_indexes(f"# indexes: studio-a={STUDIO_INDEX}, pi=https://pi.example/simple\n")
    with pytest.raises(PublisherApprovalNeeded) as e:
        policy.check(two, org="P", what="SH010")
    assert [i.url for i in e.value.indexes] == [STUDIO_INDEX, "https://pi.example/simple"] and e.value.approvable
    assert f"tgzr approve {STUDIO_INDEX}" in str(e.value) and "tgzr approve https://pi.example/simple" in str(e.value)


def test_the_commands_tell_a_running_agent(api, agent, monkeypatch):
    """`tgzr approve` and `tgzr managed-by` go through the agent when it runs: it tries again
    what the policy refused."""
    from tgzr.edge.agent import cli

    client, _http = api
    changed = []
    monkeypatch.setattr(agent.clients, "policy_changed", lambda: changed.append(1))
    monkeypatch.setattr(cli, "_running_client", lambda home: client)
    assert cli.main(["--home-dir", str(agent.home), "approve", STUDIO_INDEX]) == 0
    assert agent.publisher_policy.approvals() == {STUDIO_INDEX: STUDIO_INDEX}
    assert cli.main(["--home-dir", str(agent.home), "managed-by", "https://studio.example"]) == 0
    assert agent.managing.get() == "https://studio.example"
    client.revoke_approval(STUDIO_INDEX)
    assert len(changed) == 3


def test_no_agent_is_started_to_approve(tmp_path):
    from tgzr.edge.agent import cli

    assert cli._running_client(tmp_path / "home") is None
