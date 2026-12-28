"""Milestone 3: authentication and authorization (spec: Testing requirements).

For EVERY command and query of the installed modules: a user without the
permission, a token from the wrong issuer or audience, and an expired token
are all refused. Built-in routes open to any valid token (``authenticated``,
D48) are refused without a valid token and accepted without any role. Permissions come from the user's roles only (D37),
and roles from the org membership (D52): a valid token without one is refused (403).
"""

from __future__ import annotations

import time
import uuid

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from org_conftest import add_member, bearer, make_org_settings, post_path, sync_access, sync_members
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import AUTHENTICATED, Authenticator, AuthError, system_principal
from tgzr.orgs.org.org import Org
from tgzr.orgs.org.settings import OrgSettings

SAMPLE_PAYLOADS = {
    ("directory.Person", "register"): {"name": "A", "email": "a@b.io"},
    ("directory.Person", "rename"): {"name": "B"},
    ("directory.Person", "change_email"): {"email": "x@y.io"},
    ("directory.Person", "archive"): {},
    ("directory.Person", "link_to_member"): {"member_id": "m-1"},
    ("tasks.Assignment", "assign"): {"person_id": str(uuid.uuid4())},
    ("tasks.Assignment", "unassign"): {},
    ("tasks.Assignment", "complete"): {},
    ("tasks.Assignment", "reopen"): {},
    ("org.ModuleChange", "request"): {"op": "install", "requirement": "acme.notes"},
    ("org.ModuleChange", "complete"): {"ok": True},
    ("entities.EntityType", "define"): {"name": "shot", "title": "Shot", "allowed_parents": ["project"]},
    ("entities.EntityType", "update"): {"title": "Shot", "allowed_parents": ["project"]},
    ("entities.EntityType", "remove"): {},
    ("entities.Entity", "create"): {"type": "project", "code": "P"},
    ("entities.Entity", "rename"): {"code": "P2"},
    ("entities.Entity", "move"): {"parent_id": None},
    ("entities.Entity", "change_attributes"): {"attributes": {}},
    ("entities.Entity", "change_status"): {"status": "wip"},
    ("entities.Entity", "archive"): {},
    ("entities.Entity", "restore"): {},
    ("org.Service", "register"): {"name": "svc", "client_id": "tgzr-svc-c1"},
    ("org.Service", "remove"): {},
    ("org.Service", "issue_credential"): {"secret_hash": "0" * 64},
    ("org.Host", "enroll"): {"name": "h1", "secret_hash": "0" * 64},
    ("org.Host", "remove"): {},
    ("org.Member", "invite"): {"email": "new@test.example", "groups": ["staff"]},
    ("org.Member", "suspend"): {},
    ("org.Member", "reactivate"): {},
    ("org.Member", "remove"): {},
    ("org.Member", "activate"): {"issuer": "https://issuer.test", "subject": "x", "name": "x", "email": "x@x.io"},
    ("org.Member", "refresh_profile"): {"name": "x", "email": "x@x.io"},
    ("org.Member", "set_display_name"): {"name": "x"},
    ("org.Membership", "set_policy"): {"open": False},
    ("org.Log", "start"): {"format": 1, "version": "0.400"},
    ("user_documents.Document", "create"): {"app": "x", "name": "x", "content": {}},
    ("user_documents.Document", "replace"): {"base_revision": 1, "content": {}},
    ("user_documents.Document", "delete"): {"base_revision": 1},
    ("access.Tuple", "grant"): {"object": "org:self", "relation": "member", "subject": "group:x#member"},
    ("access.Tuple", "revoke"): {"object": "org:self", "relation": "member", "subject": "group:x#member"},
    ("access.Binding", "set"): {"permission": "tasks:read", "bindings": {"entity": ["viewer"]}},
    ("access.Binding", "reset"): {"permission": "tasks:read"},
    ("links.Link", "record_outgoing"): {
        "target_url": "https://b.test",
        "link_id": "link-0001",
        "peer_issuer": "https://issuer.test",
    },
    ("links.Link", "record_incoming"): {
        "link_id": "link-0001",
        "requester_url": "https://a.test",
        "peer_issuer": "https://issuer.test",
        "peer_subject": "org-a",
    },
    ("links.Link", "accept"): {},
    ("links.Link", "refuse"): {},
    ("links.Link", "revoke"): {},
    ("links.Link", "record_established"): {"peer_subject": "org-b", "grants": {}},
    ("links.Link", "record_peer_revoked"): {},
    ("links.Policy", "set"): {},
    ("org.PublisherPolicy", "set"): {"accepted": {}},
    ("org.PublisherPolicy", "reset"): {},
    ("org.Subject", "record_erased"): {"subject_id": "s1"},
    ("org.Reactor", "declare"): {"name": "r1", "package": "p", "publisher": "platform", "service_id": "s1"},
    ("org.Reactor", "update"): {"version": "1"},
    ("org.Reactor", "remove"): {},
    # Open to members (each level checks settings:read/write on its object): without
    # "values"/"fields" the payload is refused (422) before any key is looked up.
    ("settings.Value", "set"): {"key": "x"},
    ("settings.Value", "unset"): {"key": "x"},
    ("secrets.Secret", "create"): {"name": "x1", "value": "v"},
    ("secrets.Secret", "set_value"): {"value": "v"},
    ("secrets.Secret", "delete"): {},
    ("terms.Terms", "create"): {"name": "x1", "title": "t", "text": "x"},
    ("terms.Terms", "edit"): {"name": "x1", "title": "t", "text": "x"},
    ("terms.Terms", "retire"): {"name": "x1"},
    ("terms.Agreement", "agree"): {"name": "uploaded_images", "version": 1},
    ("avatar.Avatar", "set_picture"): {"picture": None},
}
SAMPLE_PARAMS = {
    ("entities", "get"): {"id": "x"},
    ("entities", "path"): {"id": "x"},
    ("entities", "search"): {"text": "x"},
    ("access", "check"): {"permission": "tasks:read"},
    ("org", "lookup"): {"text": "a"},
    ("access", "who"): {"object": "org:self"},
    ("edge_requirements", "edge_requirements"): {
        "client": "tgzr.edge.home==1.0.0",
        "python_version": "3.12",
        "python_platform": "x86_64-unknown-linux-gnu",
    },
    ("secrets", "reveal"): {"name": "x1"},
    ("terms", "get"): {"name": "uploaded_images"},
    ("avatar", "avatars"): {"members": []},
    ("terms", "status"): {"name": "uploaded_images"},
}


def all_routes(org):
    """(kind, call, open to any valid token) for every declared command, query and page."""
    routes = []
    for (agg, name), spec in org.registry.commands.items():
        payload = SAMPLE_PAYLOADS[(agg, name)]
        if spec.creates:
            path = f"/aggregates/{agg}/commands/{name}"
        else:
            path = f"/aggregates/{agg}/{uuid.uuid4()}/commands/{name}"
        routes.append(
            (
                f"command {agg}.{name}",
                lambda c, h, p=path, b=payload: post_path(c, p, json=b, headers=h),
                spec.permission == AUTHENTICATED,
            )
        )
    for (ns, name), spec in org.registry.queries.items():
        path = f"/queries/{ns}/{name}"
        params = SAMPLE_PARAMS.get((ns, name), {})
        routes.append(
            (
                f"query {ns}.{name}",
                lambda c, h, p=path, q=params: c.get(p, params=q, headers=h),
                spec.permission == AUTHENTICATED,
            )
        )
    for (ns, name), spec in org.registry.pages.items():
        path = f"/pages/{ns}/{name}"
        routes.append((f"page {ns}.{name}", lambda c, h, p=path: c.get(p, headers=h), spec.permission == AUTHENTICATED))
    counts = {
        kind: sum(label.startswith(kind + " ") for label, _, _ in routes) for kind in ("command", "query", "page")
    }
    assert counts == {"command": 66, "query": 37, "page": 1}  # update when modules change
    assert [label for label, _, open_ in routes if open_] == [
        "command avatar.Avatar.set_picture",  # each member sets their own picture (V3-D81)
        "command org.Member.set_display_name",  # only one's own (V3-D89)
        "command settings.Value.set",  # settings:write is checked on each level's object (V3-D49)
        "command settings.Value.unset",
        "command terms.Agreement.agree",  # each member agrees for themselves (V3-D78)
        "command user_documents.Document.create",
        "command user_documents.Document.replace",
        "command user_documents.Document.delete",
        "query access.check",
        "query edge_requirements.edge_requirements",
        "query org.attention",
        "query org.lookup",  # names for pickers and mentions, for every member (V3-D45)
        "query org.publisher_policy",  # every member's agent reads its managing org's policy (V3-D26)
        "query secrets.reveal",  # secrets:reveal is checked on the secret's object (V3-D62)
        "query settings.keys",  # keys and schemas are not data
        "query settings.effective",  # settings:read is checked on the entity (V3-D49)
        "query settings.effective_many",  # on each entity (V3-D66)
        "query settings.levels",
        "query settings.overrides",  # only the levels the caller may read (V3-D74)
        "query terms.list",  # terms are shown to every member before they agree (V3-D78)
        "query terms.get",
        "query terms.status",
        "query user_documents.list",
        "query user_documents.get",
    ]
    return routes


REFUSALS = {
    "no token": (None, 401),
    "wrong issuer": (dict(iss="https://evil.test"), 401),
    "wrong audience": (dict(aud="another-service"), 401),
    "expired": (dict(exp_in=-120), 401),  # beyond the 30 s leeway
    "not yet valid": (dict(nbf_in=600), 401),
    "user without permission": (dict(sub="norole"), 403),  # a member in no group
    "not a member": (dict(sub="stranger"), 403),
}


def _member_bound(org, label: str) -> bool:
    ns, name = label.removeprefix("query ").split(".", 1)
    perm = org.registry.queries[(ns, name)].permission
    with org.read_engine.connect() as conn:
        return "member" in org.bindings(conn).relations_for(perm, "org")


@pytest.mark.parametrize("case", list(REFUSALS))
def test_every_command_and_query_refuses(case, client, org, issuer):
    add_member(org, "norole")
    kwargs, expected = REFUSALS[case]
    headers = {} if kwargs is None else bearer(issuer.token(**kwargs))
    for label, call, open_to_all in all_routes(org):
        r = call(client, headers)
        # Queries on org:self whose permission is bound to org member are open to every member (M3).
        member_query = label.startswith("query ") and _member_bound(org, label)
        if (open_to_all or member_query) and case == "user without permission":
            # Let through: a random id is a 404 and missing parameters a 422.
            assert r.status_code in (200, 201, 404, 422), f"{label} with {case}: {r.status_code} {r.text}"
            continue
        assert r.status_code == expected, f"{label} with {case}: {r.status_code} {r.text}"
        if expected == 401:
            assert r.headers.get("www-authenticate") == "Bearer"


def test_every_command_and_query_accepts_a_permitted_call(client, org, issuer):
    headers = bearer(issuer.token())
    for label, call, _ in all_routes(org):
        r = call(client, headers)
        # Change commands target a random id (404) and assign may be rejected
        # (400): what matters is that authorization let them through.
        assert r.status_code not in (401, 403), f"{label}: {r.status_code} {r.text}"


def test_permissions_come_from_relations_not_scopes(client, org, issuer):
    add_member(org, "r", "reader")
    # A member: may read, may not create a root entity, whatever scopes the token carries.
    reader = bearer(issuer.token(sub="r", scope="openid tasks:* directory:*"))
    assert client.get("/queries/tasks/board", headers=reader).status_code == 200
    assert (
        post_path(
            client, "/aggregates/entities.Entity/commands/create", json={"type": "project", "code": "x"}, headers=reader
        ).status_code
        == 403
    )
    # Admin user: the token's scopes do not narrow the relations (D37).
    narrow = bearer(issuer.token(scope="openid"))
    assert client.get("/queries/directory/people", headers=narrow).status_code == 200
    assert (
        post_path(
            client, "/aggregates/entities.Entity/commands/create", json={"type": "project", "code": "x"}, headers=narrow
        ).status_code
        == 200
    )


def test_groups_claims_grant_nothing(client, issuer):
    """Group mapping is gone (D52): a stranger's groups claim is ignored."""
    stranger = bearer(issuer.token(sub="eve", extra={"groups": ["admins"], "roles": ["admin"]}))
    r = client.get("/queries/directory/people", headers=stranger)
    assert r.status_code == 403 and "eve@test.example is not a member" in r.json()["detail"]


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")  # the forged HMAC key is short on purpose
def test_forged_and_malformed_tokens(client, issuer):
    path = "/queries/directory/people"
    now = int(time.time())
    claims = {
        "iss": "https://issuer.test",
        "aud": "tgzr.orgs.org",
        "sub": "alice",
        "exp": now + 300,
        "groups": ["admins"],
    }
    # HMAC with a guessed secret: algorithm not allowed.
    hs = jwt.encode(claims, "secret", algorithm="HS256", headers={"kid": issuer.current})
    # Unsigned.
    none = jwt.encode(claims, None, algorithm="none", headers={"kid": issuer.current})
    # Right kid, attacker's key.
    attacker = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(claims, attacker, algorithm="RS256", headers={"kid": issuer.current})
    for tok in (hs, none, forged, "not-a-jwt", ""):
        assert client.get(path, headers={"Authorization": f"Bearer {tok}"}).status_code == 401, tok[:20]
    # Missing required claim (sub).
    nosub = issuer.token(extra={"sub": None})
    assert client.get(path, headers=bearer(nosub)).status_code == 401


def test_key_rotation_refetches_jwks_but_rate_limits_unknown_kids(client, org, issuer):
    path = "/queries/directory/people"
    assert client.get(path, headers=bearer(issuer.token())).status_code == 200
    fetches = issuer.jwks_fetches
    # Unknown kid right after a fetch: no refetch storm, refused.
    bogus = issuer.token(kid=issuer.current, extra={})
    bad_kid = jwt.encode(
        jwt.decode(bogus, options={"verify_signature": False}),
        issuer.keys[issuer.current],
        algorithm="RS256",
        headers={"kid": "nope"},
    )
    assert client.get(path, headers=bearer(bad_kid)).status_code == 401
    assert issuer.jwks_fetches == fetches
    # Rotation: allow the refresh window to pass, then a new kid triggers one refetch.
    org.authenticator._jwks._fetched_at -= 60
    issuer.rotate()
    assert client.get(path, headers=bearer(issuer.token())).status_code == 200
    assert issuer.jwks_fetches == fetches + 1


def test_identity_is_issuer_and_subject_not_email(client, org, issuer):
    add_member(org, "user-1", "admin", email="one@example.com")
    add_member(org, "user-2", "admin", email="two@example.com")
    # Both now claim the same email: each is still their own (issuer, subject).
    a = issuer.token(sub="user-1", extra={"email": "same@example.com"})
    b = issuer.token(sub="user-2", extra={"email": "same@example.com"})
    for tok in (a, b):
        r = post_path(
            client,
            "/aggregates/entities.Entity/commands/create",
            json={"type": "project", "code": "x"},
            headers=bearer(tok),
        )
        assert r.status_code == 200
    tasks = [e for e in org.store.read(after=0) if e.module == "entities" and e.stream_type == "entities.Entity"]
    assert [e.actor for e in tasks] == ["https://issuer.test|user-1", "https://issuer.test|user-2"]
    assert all(e.app == "desktop-app" for e in tasks)


def _client(config, tmp_path, issuer, first_party_modules, *, members=True, **overrides):
    settings = make_org_settings(config, tmp_path, **overrides)
    n = Org(settings, modules=first_party_modules, jwks_fetch=issuer.jwks)
    n.migrate()
    if members:
        add_member(n, "alice", "admin")
    return n, TestClient(create_app(n))


def test_request_size_limit(config, tmp_path, issuer, first_party_modules):
    n, c = _client(config, tmp_path, issuer, first_party_modules, max_request_bytes=200)
    with c:
        r = post_path(
            c,
            "/aggregates/entities.Entity/commands/create",
            json={"type": "project", "code": "x" * 400},
            headers=bearer(issuer.token()),
        )
        assert r.status_code == 413
    n.close()


def test_rate_limit(config, tmp_path, issuer, first_party_modules):
    n, c = _client(config, tmp_path, issuer, first_party_modules, rate_limit_per_minute=5)
    with c:
        h = bearer(issuer.token())
        codes = [c.get("/queries/tasks/board", headers=h).status_code for _ in range(8)]
        assert codes[:5] == [200] * 5 and codes[-1] == 429
        assert c.get("/health").status_code == 200  # health is exempt
        # A new garbage token per request does not evade the limit: the
        # per-address bucket (4x) still applies.
        codes = [c.get("/queries/tasks/board", headers=bearer(f"junk{i}")).status_code for i in range(25)]
        assert 429 in codes and set(codes) <= {401, 429}
    n.close()


def test_cors_off_by_default_and_configurable(client, config, tmp_path, issuer, first_party_modules):
    pre = {"Origin": "https://app.example", "Access-Control-Request-Method": "GET"}
    r = client.options("/queries/tasks/board", headers=pre)
    assert "access-control-allow-origin" not in r.headers
    # Same database as 'client': same master key, members already there.
    n, c = _client(
        config,
        tmp_path / "c",
        issuer,
        first_party_modules,
        members=False,
        master_key=client.app.state.org.settings.master_key,
        cors_origins=["https://app.example"],
    )
    with c:
        r = c.options("/queries/tasks/board", headers=pre)
        assert r.headers.get("access-control-allow-origin") == "https://app.example"
    n.close()


def test_issuer_discovery_mismatch_explains_both_values(monkeypatch):
    """Regression: a trailing slash in OIDC_ISSUER gave an opaque error."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"issuer": "https://id.example", "jwks_uri": "https://id.example/jwks"})

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler)))
    auth = Authenticator(OrgSettings(_env_file=None, oidc_issuer="https://id.example/"))
    with pytest.raises(AuthError) as exc:
        auth._fetch_jwks()
    assert "'https://id.example/'" in str(exc.value) and "'https://id.example'" in str(exc.value)
    assert "trailing slash" in str(exc.value)


# -- email claims from UserInfo (providers that keep them out of access tokens) --------

NO_EMAIL = {"email": None, "email_verified": None}


def test_first_sign_in_reads_the_email_from_userinfo(config, tmp_path, issuer, first_party_modules):
    calls = []
    mode = {"fail": False, "wrong_sub": False}

    def userinfo(token):
        calls.append(token)
        if mode["fail"]:
            raise ConnectionError("provider down")
        sub = jwt.decode(token, options={"verify_signature": False})["sub"]
        return {
            "sub": "someone-else" if mode["wrong_sub"] else sub,
            "email": f"{sub.upper()}@Test.Example",  # matched case-insensitively
            "email_verified": True,
            "name": sub.title(),
        }

    settings = make_org_settings(config, tmp_path)
    n = Org(settings, modules=first_party_modules, jwks_fetch=issuer.jwks, userinfo_fetch=userinfo)
    n.migrate()
    with TestClient(create_app(n)) as c:
        n.bootstrap_admin()  # nothing to do: no admin_email
        assert not n.has_members()
        add_member(n, "alice", "admin")
        # A bound member: UserInfo is only asked for the profile refresh, at most
        # once per interval, and its name is kept in step.
        assert c.get("/queries/tasks/board", headers=bearer(issuer.token(extra=NO_EMAIL))).status_code == 200
        assert len(calls) == 1
        assert (
            c.get("/queries/tasks/board", headers=bearer(issuer.token(extra=NO_EMAIL | {"jti": "w"}))).status_code
            == 200
        )
        assert len(calls) == 1
        sync_members(n)
        assert n.member_book.by_identity("https://issuer.test", "alice").name == "Alice"
        calls.clear()
        # UserInfo answering for another subject: refused.
        post_path(
            c,
            "/aggregates/org.Member/commands/invite",
            json={"email": "bob@test.example", "groups": ["reader"]},
            headers=bearer(issuer.token()),
        )
        mode["wrong_sub"] = True
        r = c.get("/queries/tasks/board", headers=bearer(issuer.token(sub="bob", extra=NO_EMAIL | {"jti": "x"})))
        assert r.status_code == 401 and "sub" in r.json()["detail"]
        # UserInfo unreachable: refused (fail closed).
        mode.update(wrong_sub=False, fail=True)
        r = c.get("/queries/tasks/board", headers=bearer(issuer.token(sub="bob", extra=NO_EMAIL | {"jti": "y"})))
        assert r.status_code == 401 and "UserInfo unavailable" in r.json()["detail"]
        # Email only in UserInfo: the first sign-in claims the invitation.
        mode["fail"] = False
        bob = bearer(issuer.token(sub="bob", extra=NO_EMAIL))
        assert c.get("/queries/tasks/board", headers=bob).status_code == 200
        sync_access(n)  # the invitation's group tuples, written at activation
        me = c.get("/me", headers=bob).json()
        assert me["groups"] == ["reader"]
        sync_members(n)
        rows = c.get("/queries/org/members", headers=bearer(issuer.token())).json()
        assert {(m["email"], m["name"], m["subject"], m["state"]) for m in rows} >= {
            ("bob@test.example", "Bob", "bob", "active")
        }
    n.close()


def test_a_token_with_the_email_but_no_name_gets_the_name_from_userinfo(config, tmp_path, issuer, first_party_modules):
    """Some providers put the email in the access token, and the name in UserInfo only."""
    mode = {"fail": False}

    def userinfo(token):
        if mode["fail"]:
            raise ConnectionError("provider down")
        sub = jwt.decode(token, options={"verify_signature": False})["sub"]
        return {"sub": sub, "name": sub.title()}

    n = Org(
        make_org_settings(config, tmp_path, member_profile_refresh_seconds=1),
        modules=first_party_modules,
        jwks_fetch=issuer.jwks,
        userinfo_fetch=userinfo,
    )
    n.migrate()
    admin = system_principal("test", ("*",))

    def sign_in(sub: str, jti: str) -> str:
        n.authenticator.authenticate(issuer.token(sub=sub, extra={"name": None, "jti": jti}))
        sync_members(n)
        return n.member_book.by_identity("https://issuer.test", sub).name

    for sub in ("ann", "bob"):
        n.commands.execute(admin, "org.Member", "invite", {"email": f"{sub}@test.example"})
    sync_members(n)
    assert sign_in("ann", "1") == "Ann"
    mode["fail"] = True  # the sign-in goes on without the name...
    assert sign_in("bob", "1") == "bob@test.example"
    mode["fail"] = False  # ...and a later request corrects it
    time.sleep(1.1)
    assert sign_in("bob", "2") == "Bob"
    n.close()


# -- /me: what a UI shows for the person ----------------------------------------------------


def _me_org(config, tmp_path, issuer, first_party_modules, userinfo):
    n = Org(
        make_org_settings(config, tmp_path),
        modules=first_party_modules,
        jwks_fetch=issuer.jwks,
        userinfo_fetch=userinfo,
    )
    n.migrate()
    add_member(n, "alice", "admin")
    return n


def test_me_gives_name_username_and_picture_from_userinfo(config, tmp_path, issuer, first_party_modules):
    calls = []

    def userinfo(token):
        calls.append(1)
        return {
            "sub": "alice",
            "name": "Alice Liddell",
            "preferred_username": "alice.l",
            "picture": "https://img.example/alice.png",
        }

    n = _me_org(config, tmp_path, issuer, first_party_modules, userinfo)
    with TestClient(create_app(n)) as c:
        me = c.get("/me", headers=bearer(issuer.token())).json()
        assert me["name"] == "Alice Liddell"
        assert me["display_name"] == "Alice Liddell"
        assert me["preferred_username"] == "alice.l"
        assert me["picture"] == "https://img.example/alice.png"
    n.close()


def test_me_falls_back_when_the_provider_gives_less(config, tmp_path, issuer, first_party_modules):
    # No name, no username, no picture: display_name is the email's local part, and
    # preferred_username falls back to display_name.
    n = _me_org(config, tmp_path, issuer, first_party_modules, lambda t: {"sub": "alice"})
    with TestClient(create_app(n)) as c:
        me = c.get("/me", headers=bearer(issuer.token(extra={"email": "Alice.L@test.example"}))).json()
        assert me["name"] == "" and me["picture"] is None
        assert me["display_name"] == "Alice.L" and me["preferred_username"] == "Alice.L"
    n.close()


def test_me_survives_a_userinfo_outage(config, tmp_path, issuer, first_party_modules):
    def userinfo(token):
        raise ConnectionError("provider down")

    n = _me_org(config, tmp_path, issuer, first_party_modules, userinfo)
    with TestClient(create_app(n)) as c:
        r = c.get("/me", headers=bearer(issuer.token(extra={"name": "Alice"})))
        assert r.status_code == 200
        assert r.json()["display_name"] == "Alice" and r.json()["picture"] is None
    n.close()
