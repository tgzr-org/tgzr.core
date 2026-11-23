"""Admin UI (D38): NiceGUI at /adminui, OIDC code + PKCE sign-in, Overview and Events.

Runs the real org app in process with NiceGUI's user simulation; the
identity provider is the fake one from test_sdk.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import urllib.parse
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

pytest.importorskip("nicegui")

from nicegui.testing.general import nicegui_reset_globals  # noqa: E402
from nicegui.testing.user import User  # noqa: E402
from org_conftest import (  # noqa: E402  # noqa: E402
    AUDIENCE,
    ROLE_PERMISSIONS,
    FakeProvider,
    RoutingTransport,
    add_member,
    bearer,
    make_org_settings,
    member_token,
    store_roles,
    sync_members,
)
from tgzr.orgs.org.api.app import create_app  # noqa: E402
from tgzr.orgs.org.auth import system_principal  # noqa: E402
from tgzr.orgs.org.db import StoreConfig  # noqa: E402
from tgzr.orgs.org.org import Org  # noqa: E402
from tgzr.orgs.org.ui import admin  # noqa: E402
from tgzr.orgs.org.ui.admin import AdminUIError  # noqa: E402

ADMIN = system_principal("test")


class Env:
    def __init__(self, org: Any, user: User, provider: FakeProvider, http: httpx.AsyncClient):
        self.org, self.user, self.provider, self.http = org, user, provider, http
        self.redirects: list[str] = []

    def authorize(self, url: str, **claims: Any) -> str:
        """What the provider's login page does: returns the redirect back to the org."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
        code = secrets.token_urlsafe(16)
        self.provider.codes[code] = {
            "challenge": q["code_challenge"],
            "redirect_uri": q["redirect_uri"],
            "scope": q["scope"],
        }
        self.provider.claims = claims
        return f"{q['redirect_uri']}?{urllib.parse.urlencode({'code': code, 'state': q['state']})}"

    async def start_sign_in(self) -> str:
        """Click 'Sign in'; returns the provider URL the browser was sent to."""
        await self.user.open("/adminui/login")
        self.user.find(marker="sign-in").click()
        for _ in range(100):
            if self.redirects:
                return self.redirects[-1]
            await asyncio.sleep(0.02)
        raise AssertionError("no redirect to the provider")

    async def sign_in(self, expect_ok: bool = True, **claims: Any) -> None:
        back = self.authorize(await self.start_sign_in(), **claims)
        await self.user.open(back.removeprefix("http://test"))
        if expect_ok:
            await self.user.should_see(marker="whoami", retries=20)


async def _until(check: Any, timeout: float = 2.0) -> None:
    for _ in range(int(timeout / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    assert check()


@asynccontextmanager
async def admin_env(tmp_path, issuer, modules, monkeypatch, **overrides):
    os.environ["NICEGUI_USER_SIMULATION"] = "true"
    provider = FakeProvider(issuer)
    original_token = issuer.token

    def token(**kw: Any) -> str:  # lets a test choose the signed-in user's claims
        return original_token(**{**kw, **getattr(provider, "claims", {})})

    monkeypatch.setattr(issuer, "token", token)
    monkeypatch.setattr(admin, "_http", lambda: httpx.Client(transport=RoutingTransport(provider), timeout=10))
    try:
        with nicegui_reset_globals():
            settings = make_org_settings(
                StoreConfig(backend="sqlite", sqlite_path=str(tmp_path / "org.sqlite")),
                tmp_path,
                admin_ui=True,
                admin_ui_storage_secret="s" * 32,
                admin_ui_storage_dir=str(tmp_path / "admin-ui"),
                oidc_client_id="acme-desktop",
                **overrides,
            )
            org = Org(settings, modules=modules, jwks_fetch=issuer.jwks)
            org.migrate()
            add_member(org, "alice", "admin")
            org.catch_up()  # the directory registers alice as a person (D52)
            app = create_app(org)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as http:
                    env = Env(org, User(http), provider, http)
                    monkeypatch.setattr(admin, "_redirect", env.redirects.append)
                    yield env
            org.close()
    finally:
        os.environ.pop("NICEGUI_USER_SIMULATION", None)


@pytest.fixture
async def env(tmp_path, issuer, first_party_modules, monkeypatch):
    async with admin_env(tmp_path, issuer, first_party_modules, monkeypatch) as e:
        yield e


async def test_unauthenticated_visit_goes_to_login(env):
    await env.user.open("/adminui/")
    await env.user.should_see(marker="sign-in")
    await env.user.should_not_see(marker="whoami")


async def test_sign_in_uses_pkce_and_the_orgs_client(env):
    url = await env.start_sign_in()
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
    assert url.startswith("https://issuer.test/authorize?")
    assert q["client_id"] == "acme-desktop" and q["response_type"] == "code"
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43
    assert q["redirect_uri"] == "http://test/adminui/callback"
    assert q["scope"] == "openid offline_access email profile" and q["audience"] == AUDIENCE


async def test_callback_signs_in_and_shows_overview(env):
    await env.sign_in()
    await env.user.should_see(marker="whoami")
    await env.user.should_see("signed in as alice")
    await env.user.should_see("Overview")
    modules = env.user.find(marker="modules").elements.pop()
    assert [r["namespace"] for r in modules.rows] == [
        "directory",
        "edge_requirements",
        "org",
        "tasks",
        "user_documents",
    ]
    status = env.user.find(marker="status").elements.pop()
    assert all(r["error"] == "" for r in status.rows) and len(status.rows) >= 2
    await env.user.should_see("Health: ok")
    await env.user.should_see(marker="nav-events")
    # Tokens stay on the server.
    page = await env.http.get("/adminui/")
    assert "eyJ" not in page.text


async def test_bad_state_is_refused(env):
    back = env.authorize(await env.start_sign_in())
    forged = back.replace("state=", "state=x")
    await env.user.open(forged.removeprefix("http://test"))
    await env.user.should_see("state mismatch (possible CSRF); sign-in aborted")
    await env.user.open("/adminui/")
    await env.user.should_see(marker="sign-in")


async def test_token_the_org_refuses_shows_the_reason(env):
    await env.sign_in(expect_ok=False, aud="someone-else")
    await env.user.should_see("this org refused the token", retries=10)
    await env.user.open("/adminui/")
    await env.user.should_see(marker="sign-in")


async def test_user_without_role(env):
    add_member(env.org, "norole")
    await env.sign_in(sub="norole")
    await env.user.should_see(marker="no-role")


async def test_not_a_member_sees_why(env):
    await env.sign_in(expect_ok=False, sub="stranger")
    await env.user.should_see("This org refused your sign-in: stranger@test.example is not a member", retries=10)
    await env.user.open("/adminui/")
    await env.user.should_see(marker="sign-in")


async def test_suspended_member_is_signed_out_with_the_reason(env):
    mid = add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    env.org.commands.execute(system_principal("test"), "org.Member", "suspend", {}, mid)
    sync_members(env.org)
    await env.user.open("/adminui/")
    await env.user.should_see("This org refused your sign-in: membership suspended", retries=20)
    await env.user.should_see(marker="sign-in")


async def test_events_need_org_events_read(env):
    add_member(env.org, "r", "reader")
    await env.sign_in(sub="r")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-events")
    await env.user.open("/adminui/events")
    await env.user.should_see(marker="forbidden")


async def test_admin_pages_through_events(env, monkeypatch):
    monkeypatch.setattr(admin, "EVENTS_PAGE", 3)
    assert env.org.store.max_position() == 3  # alice: Invited, Activated, her directory Person
    for i in range(5):
        env.org.commands.execute(ADMIN, "tasks.Task", "create", {"title": f"t{i}"})
    await env.sign_in()
    await env.user.open("/adminui/events")
    await env.user.should_see(marker="events")
    table = env.user.find(marker="events").elements.pop()
    await _until(lambda: [r["position"] for r in table.rows] == [1, 2, 3])  # rows load asynchronously
    assert table.rows[0]["event_type"] == "org.Member.Invited"
    assert table.rows[2]["event_type"] == "directory.Person.Registered"
    assert table.rows[2]["actor"] == "org|reaction:directory.register_member"
    env.user.find(marker="next").click()
    await _until(lambda: [r["position"] for r in table.rows] == [4, 5, 6])
    env.user.find(marker="next").click()
    await _until(lambda: [r["position"] for r in table.rows] == [7, 8])
    env.user.find(marker="prev").click()
    await _until(lambda: [r["position"] for r in table.rows] == [4, 5, 6])


async def test_sign_out_clears_the_session(env):
    await env.sign_in()
    await env.user.should_see(marker="whoami")
    env.user.find(marker="sign-out").click()
    await env.user.should_see(marker="sign-in")
    await env.user.open("/adminui/")
    await env.user.should_see(marker="sign-in")


async def test_api_routes_unaffected(env, issuer):
    r = await env.http.get("/info")
    assert r.status_code == 200 and r.json()["organization"] == "acme"
    r = await env.http.get("/queries/tasks/board", headers=bearer(issuer.token()))
    assert r.status_code == 200
    pid = env.org.commands.execute(ADMIN, "directory.Person", "register", {"name": "A", "email": "a@x.io"}).aggregate_id
    r = await env.http.post(f"/admin/subjects/{pid}/erase", headers=bearer(issuer.token()))
    assert r.status_code == 200, r.text


def test_admin_ui_off_by_default(client):
    assert client.get("/adminui/").status_code == 404


def test_admin_ui_needs_a_storage_secret(tmp_path, issuer, first_party_modules):
    s = make_org_settings(
        StoreConfig(backend="sqlite", sqlite_path=str(tmp_path / "n.sqlite")), tmp_path, admin_ui=True
    )
    n = Org(s, modules=first_party_modules, jwks_fetch=issuer.jwks)
    try:
        with pytest.raises(AdminUIError, match="admin_ui_storage_secret"):
            create_app(n)
    finally:
        n.close()


# -- Tokens page (D40) ------------------------------------------------------------------


async def test_tokens_need_org_tokens_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-tokens")
    await env.user.open("/adminui/tokens")
    await env.user.should_see(marker="forbidden")


async def test_create_shows_the_token_once_then_revoke(env):
    await env.sign_in()
    await env.user.should_see(marker="nav-tokens")
    await env.user.open("/adminui/tokens")
    await env.user.should_see(marker="no-tokens")
    env.user.find(marker="token-name").type("reactor")
    roles = env.user.find(marker="token-roles").elements.pop()
    assert "member" in roles.options and "admin" in roles.options
    roles.value = ["member"]
    env.user.find(marker="token-create").click()
    await env.user.should_see(marker="new-token", retries=50)
    plaintext = env.user.find(marker="new-token").elements.pop().value
    p = env.org.authenticator.authenticate(plaintext)
    tid = p.subject.removeprefix("token:")
    assert p.roles == {"member"} and env.org.tokens.get(tid).created_by == "https://issuer.test|alice"
    env.user.find(marker="close-token").click()
    await env.user.should_see(marker=f"token-{tid}", retries=20)
    row = env.user.find(marker=f"token-{tid}").elements.pop()
    texts = [getattr(e, "text", "") for e in row.descendants()]
    assert tid in texts and plaintext not in str(texts)
    env.user.find(marker=f"revoke-{tid}").click()
    await env.user.should_see(marker="confirm-revoke", retries=20)
    env.user.find(marker="confirm-revoke").click()
    await _until(lambda: env.org.tokens.get(tid).status == "revoked")
    await env.user.should_see(marker=f"status-{tid}", retries=20)
    await _until(lambda: env.user.find(marker=f"status-{tid}").elements.pop().text == "revoked")


async def test_create_refuses_roles_beyond_the_callers(env):
    store_roles(
        env.org,
        {k: v for k, v in ROLE_PERMISSIONS.items() if k != "admin"}
        | {"token_admin": ["org:tokens:admin", "tasks:read"]},
    )
    add_member(env.org, "ta", "token_admin")
    await env.sign_in(sub="ta")
    await env.user.open("/adminui/tokens")
    roles = await _el(env, "token-roles")
    assert "member" not in roles.options and "tasks_reader" in roles.options
    env.user.find(marker="token-name").type("x")
    roles.value = ["tasks_reader"]
    env.user.find(marker="token-create").click()
    await env.user.should_see(marker="new-token", retries=50)


async def _el(env, marker):
    await env.user.should_see(marker=marker, retries=20)
    return env.user.find(marker=marker).elements.pop()


# -- roles (D46): the built-in module's remote_ui page ---------------------------------------------


async def test_roles_need_org_roles_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_not_see(marker="nav-roles")
    await env.user.open("/adminui/roles")
    await env.user.should_see(marker="forbidden")


async def test_roles_page_edits_roles_through_the_api(env, issuer):
    await env.sign_in()
    await env.user.should_see(marker="nav-roles")
    await env.user.open("/adminui/roles")
    await env.user.should_see(marker="seed-banner", retries=20)
    # Save the seed 'member' role with fewer permissions: roles are stored from now on.
    (await _el(env, "perms-member")).value = ["tasks:read"]
    env.user.find(marker="save-member").click()
    await _until(lambda: env.org.roles.source == "events", timeout=5)
    assert env.org.roles.snapshot() == {"admin": {"*"}, "member": {"tasks:read"}}
    await env.user.should_not_see(marker="seed-banner", retries=50)  # reloaded
    await env.user.should_see(marker="delete-member", retries=20)
    # A rejected command shows the API's reason.
    env.user.find(marker="new-name").type("member")
    env.user.find(marker="create-role").click()
    await env.user.should_see("already exists", retries=50)
    member = await env.http.get("/me", headers=bearer(member_token(env.org, issuer, "m", "member")))
    assert member.json()["permissions"] == ["tasks:read"]


# -- members (D52): the built-in module's remote_ui page ---------------------------------------------


async def test_members_need_org_members_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_not_see(marker="nav-members")
    await env.user.open("/adminui/members")
    await env.user.should_see(marker="forbidden")


async def test_members_page_invites_and_suspends(env, issuer):
    bob = add_member(env.org, "bob", "member")
    await env.sign_in()
    await env.user.should_see(marker="nav-members")
    await env.user.open("/adminui/members")
    await env.user.should_see(marker=f"member-{bob}", retries=20)
    await env.user.should_see(marker=f"suspend-{bob}")
    # Invite carol as a reader.
    env.user.find(marker="invite-email").type("Carol@Example.com")
    (await _el(env, "invite-roles")).value = ["reader"]
    env.user.find(marker="invite-member").click()
    await _until(lambda: env.org.member_book.by_email("carol@example.com") is not None, timeout=5)
    assert env.org.member_book.by_email("carol@example.com").roles == ("reader",)
    # Suspend bob: his next request is refused with the reason.
    await env.user.should_see(marker=f"suspend-{bob}", retries=20)
    env.user.find(marker=f"suspend-{bob}").click()
    await _until(lambda: env.org.member_book.by_identity("https://issuer.test", "bob").state == "suspended", timeout=5)
    r = await env.http.get("/me", headers=bearer(issuer.token(sub="bob")))
    assert r.status_code == 403 and r.json()["detail"] == "membership suspended"
    # The page refuses to suspend or remove yourself: no buttons on your own row.
    alice = env.org.member_book.by_identity("https://issuer.test", "alice").id
    await env.user.should_see(marker=f"member-{alice}", retries=20)
    await env.user.should_not_see(marker=f"suspend-{alice}")


# -- modules (D47) ------------------------------------------------------------------------------


async def test_modules_need_org_modules_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_not_see(marker="nav-modules")
    await env.user.open("/adminui/modules")
    await env.user.should_see(marker="forbidden")


async def test_modules_page_without_supervisor(env, monkeypatch):
    from tgzr.orgs.org.module_ops import SUPERVISOR_ENV

    monkeypatch.delenv(SUPERVISOR_ENV, raising=False)
    await env.sign_in()
    await env.user.should_see(marker="nav-modules")
    await env.user.open("/adminui/modules")
    await env.user.should_see(marker="unsupervised", retries=20)
    for ns in ("org", "directory", "tasks"):
        await env.user.should_see(marker=f"module-{ns}")
    await env.user.should_see(marker="update-org", retries=50)  # update check ran: "built in"


async def test_modules_page_requests_an_install(env, monkeypatch):
    from tgzr.orgs.org.builtin import module_changes
    from tgzr.orgs.org.module_ops import SUPERVISOR_ENV, ModuleOps

    signals: list[str] = []
    monkeypatch.setenv(SUPERVISOR_ENV, "4242")
    monkeypatch.setattr(module_changes, "notify_supervisor", lambda: signals.append("usr1"))
    await env.sign_in()
    await env.user.open("/adminui/modules")
    await env.user.should_see(marker="install", retries=20)
    await env.user.should_not_see(marker="unsupervised")
    env.user.find(marker="install-requirement").type("acme.notes>=1")
    env.user.find(marker="install-button").click()
    ops = ModuleOps(env.org.settings.project_dir)
    await _until(lambda: ops.pending() is not None, timeout=5)  # the org's reaction wrote it
    assert ops.pending().requirement == "acme.notes>=1" and signals == ["usr1"]
    await env.user.should_see(marker="pending", retries=50)
    # A second request is refused while the first is pending.
    env.user.find(marker="install-requirement").type("acme.other")
    env.user.find(marker="install-button").click()
    await env.user.should_see("in progress", retries=50)


async def test_modules_page_warns_about_home_plugin_conflicts(tmp_path, issuer, first_party_modules, monkeypatch):
    from tgzr.libs.package_management import ResolutionError
    from tgzr.orgs.org.modules import Module

    acme = Module("acme", "1.0.0", publisher="platform", edge_requirements=lambda e: ["acme-plugin>=2"])
    other = Module("other", "1.0.0", publisher="platform", edge_requirements=lambda e: ["acme-plugin<2", "x"])

    def resolver(requirements, target, *, indexes=()):
        raise ResolutionError("Because acme-plugin>=2 and acme-plugin<2 are incompatible, ...")

    async with admin_env(tmp_path, issuer, [*first_party_modules, acme, other], monkeypatch) as env:
        env.org.edge_requirements.resolver = resolver
        await env.sign_in()
        await env.user.open("/adminui/modules")
        await env.user.should_see(marker="edge-none", retries=20)
        env.user.find(marker="edge-roles").type("member")
        env.user.find(marker="edge-check").click()
        await env.user.should_see(marker="edge-check-result", retries=50)
        await env.user.should_see("Conflict between acme, other on acme-plugin")
        await env.user.should_see(marker="edge-warning")  # now among the recent requests
        assert [r.roles for r in env.org.edge_requirements.recent()] == [["member"]]
