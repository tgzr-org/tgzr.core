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
    FakeProvider,
    RoutingTransport,
    add_member,
    bearer,
    make_org_settings,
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
                entity_template="empty",  # keeps the log to the events these tests count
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
        "access",
        "avatar",
        "directory",
        "edge_requirements",
        "entities",
        "links",
        "org",
        "secrets",
        "settings",
        "tasks",
        "terms",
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


async def test_member_in_no_group_sees_no_admin_page(env):
    """V3-D84: a member in no group is an org member (default seed), with no admin relation."""
    add_member(env.org, "norole")
    await env.sign_in(sub="norole")
    await env.user.should_see("Overview")
    for nav in ("nav-events", "nav-members", "nav-services", "nav-modules", "nav-access"):
        await env.user.should_not_see(marker=nav)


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
    # The log marker, the two seed tuples; alice: her group tuple, Invited, Activated, her directory Person.
    assert env.org.store.max_position() == 7
    for i in range(5):
        env.org.commands.execute(ADMIN, "directory.Person", "register", {"name": f"p{i}", "email": f"p{i}@x.io"})
    await env.sign_in()
    await env.user.open("/adminui/events")
    await env.user.should_see(marker="events")
    table = env.user.find(marker="events").elements.pop()
    await _until(lambda: [r["position"] for r in table.rows] == [1, 2, 3])  # rows load asynchronously
    first = env.org.store.read(after=0, limit=3)
    assert [r["event_type"] for r in table.rows] == [e.event_type for e in first]
    assert table.rows[0]["event_type"] == "org.Log.Started"
    env.user.find(marker="next").click()
    await _until(lambda: [r["position"] for r in table.rows] == [4, 5, 6])
    env.user.find(marker="next").click()
    await _until(lambda: [r["position"] for r in table.rows] == [7, 8, 9])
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


# -- Services page (V3-D12) -----------------------------------------------------------


async def test_services_need_org_services_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-services")
    await env.user.open("/adminui/services")
    await env.user.should_see(marker="forbidden")


async def test_register_with_an_org_issued_credential(env):
    """V3-D55: without an IdP client id, the org issues the credential and shows the secret once."""
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    await env.sign_in()
    await env.user.open("/adminui/services")
    await env.user.should_see(marker="no-services")
    env.user.find(marker="service-name").type("bridge")
    env.user.find(marker="service-create").click()
    await env.user.should_see(marker="new-secret", retries=50)
    cid = env.user.find(marker="new-client-id").elements.pop().value
    assert cid.startswith("tgzr-svc-")
    secret = env.user.find(marker="new-secret").elements.pop().value
    # The credential is a second event: wait for it, not only for the service.
    await _until(
        lambda: (env.org.service_book.refresh() or True) and env.org.service_book.check_credential(cid, secret)
    )
    assert env.org.service_book.by_identity(ORG_ISSUER, cid) is not None


async def test_remove_a_service(env):
    from org_conftest import add_service

    sid = add_service(env.org, "reactor")
    await env.sign_in()
    await env.user.open("/adminui/services")
    await env.user.should_see(marker=f"service-{sid}", retries=50)
    env.user.find(marker=f"remove-{sid}").click()
    await _until(lambda: (env.org.service_book.refresh() or True) and env.org.service_book.by_id(sid) is None)


async def _el(env, marker):
    await env.user.should_see(marker=marker, retries=20)
    return env.user.find(marker=marker).elements.pop()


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
    # Invite carol into bob's group.
    env.user.find(marker="invite-email").type("Carol@Example.com")
    (await _el(env, "invite-groups")).value = ["member"]
    env.user.find(marker="invite-member").click()
    await _until(lambda: env.org.member_book.by_email("carol@example.com") is not None, timeout=5)
    assert list(env.org.member_book.by_email("carol@example.com").groups) == ["member"]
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


async def test_members_page_invites_into_a_typed_new_group(env):
    await env.sign_in()
    await env.user.open("/adminui/members")
    groups = await _el(env, "invite-groups")
    assert "td" not in groups.options
    env.user.find(marker="invite-email").type("dave@example.com")
    # What Quasar sends for a typed value: the new name as a string, not an option.
    env.user.find(marker="invite-groups").trigger("update:model-value", ["td"])
    assert groups.value == ["td"]
    env.user.find(marker="invite-member").click()
    await _until(lambda: env.org.member_book.by_email("dave@example.com") is not None, timeout=5)
    assert list(env.org.member_book.by_email("dave@example.com").groups) == ["td"]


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
    env.user.find(marker="install-requirement").type("acme.notes>=1, acme.wiki")
    env.user.find(marker="install-button").click()
    ops = ModuleOps(env.org.settings.project_dir)
    await _until(lambda: ops.pending() is not None, timeout=5)  # the org's reaction wrote it
    assert ops.pending().requirement == "acme.notes>=1\nacme.wiki" and signals == ["usr1"]
    await env.user.should_see(marker="pending", retries=50)
    # A second request is refused while the first is pending.
    env.user.find(marker="install-requirement").type("acme.other")
    env.user.find(marker="install-button").click()
    await env.user.should_see("in progress", retries=50)


async def test_modules_page_shows_the_index_and_requests_a_pin(env, monkeypatch):
    """A module locked from an index its publisher allows but not the main one: a warning, Pin."""
    from tgzr.orgs.org.builtin import module_changes
    from tgzr.orgs.org.module_ops import SUPERVISOR_ENV, ModuleOps
    from tgzr.orgs.org.modules.loader import LoadedModule

    main, other = "https://pi.example/tgzr/beta", "https://pi.example/studio/beta/+simple"
    monkeypatch.setenv(SUPERVISOR_ENV, "4242")
    monkeypatch.setattr(module_changes, "notify_supervisor", lambda: None)
    lm = env.org.registry.modules["tasks"]
    monkeypatch.setattr(env.org.settings, "trusted_publishers", {lm.module.publisher: [main, other]})
    env.org.registry.modules["tasks"] = LoadedModule(lm.module, "tgzr.orgs.modules.tasks", f"registry:{other}")
    lm = env.org.registry.modules["directory"]
    env.org.registry.modules["directory"] = LoadedModule(lm.module, "tgzr.orgs.modules.directory", f"registry:{main}")
    await env.sign_in()
    await env.user.open("/adminui/modules")
    await env.user.should_see(marker="modules-to-pin", retries=20)
    [tasks] = env.user.find(marker="index-tasks").elements
    assert "text-warning" in tasks.classes
    await env.user.should_see("studio/beta", marker="index-tasks")
    [directory] = env.user.find(marker="index-directory").elements
    assert directory.text == "tgzr/beta"  # its main index: no warning
    env.user.find(marker="pin-modules").click()
    await env.user.should_see(marker="confirm-change")
    env.user.find(marker="confirm-change").click()
    ops = ModuleOps(env.org.settings.project_dir)
    await _until(lambda: ops.pending() is not None, timeout=5)
    assert ops.pending().op == "pin"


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
        env.user.find(marker="edge-groups").type("td")
        env.user.find(marker="edge-relations").type("member")
        env.user.find(marker="edge-check").click()
        await env.user.should_see(marker="edge-check-result", retries=50)
        await env.user.should_see("Conflict between acme, other on acme-plugin")
        await env.user.should_see(marker="edge-warning")  # now among the recent requests
        assert [(r.groups, r.relations) for r in env.org.edge_requirements.recent()] == [(["td"], ["member"])]


# -- Entities page (V3-D15) -------------------------------------------------------------


async def test_entities_page_defines_a_type_and_creates_entities(env):
    await env.sign_in()
    await env.user.should_see(marker="nav-entities")
    await env.user.open("/adminui/entities")
    await env.user.should_see(marker="entity-types")
    env.user.find(marker="new-type-name").type("project")
    env.user.find(marker="new-type-title").type("Project")
    env.user.find(marker="new-type-parents").type("org")
    env.user.find(marker="new-type-define").click()
    await env.user.should_see(marker="type-project", retries=50)
    env.user.find(marker="new-entity-type").type("project")
    env.user.find(marker="new-entity-code").type("ALPHA")
    env.user.find(marker="new-entity-create").click()
    await env.user.should_see(marker="entity-ALPHA", retries=50)
    env.user.find(marker="new-entity-type").type("nope")
    env.user.find(marker="new-entity-code").type("X")
    env.user.find(marker="new-entity-create").click()
    await _until(lambda: "unknown entity type" in env.user.find(marker="entity-error").elements.pop().text)


async def test_an_entity_editor_who_is_not_an_admin_creates_under_the_entity(env):
    """Creating is decided on the parent: no form at the top level, a form inside the entity
    the member edits; Archive shows on what they may write."""
    from org_conftest import grant

    for name, parents in (("folder", ["org"]), ("project", ["org", "folder"])):
        payload = {"name": name, "title": name.title(), "allowed_parents": parents}
        env.org.commands.execute(ADMIN, "entities.EntityType", "define", payload)
    studio = env.org.commands.execute(
        ADMIN, "entities.Entity", "create", {"type": "folder", "code": "STUDIO", "name": "Studio"}
    ).aggregate_id
    env.org.commands.execute(ADMIN, "entities.Entity", "create", {"type": "folder", "code": "OTHER", "name": "Other"})
    grant(env.org, f"entity:{studio}#editor@group:tds#member")
    add_member(env.org, "td", "tds")
    await env.sign_in(sub="td")
    await env.user.open("/adminui/entities")
    await env.user.should_see(marker="entity-STUDIO", retries=50)
    await env.user.should_not_see(marker="new-entity-form")
    await env.user.should_see(marker="archive-STUDIO")  # archiving is decided on the entity itself
    await env.user.should_not_see(marker="archive-OTHER")
    env.user.find("STUDIO").click()
    await env.user.should_see(marker="new-entity-form", retries=50)
    env.user.find(marker="new-entity-type").type("project")
    env.user.find(marker="new-entity-code").type("SHOW")
    env.user.find(marker="new-entity-create").click()
    await env.user.should_see(marker="entity-SHOW", retries=50)
    await env.user.should_see(marker="archive-SHOW")
    env.user.find(marker="entity-up").click()
    await env.user.should_not_see(marker="new-entity-form", retries=50)


async def test_entities_page_sets_and_resets_settings(tmp_path, issuer, first_party_modules, monkeypatch):
    """V3-D49: the org root's settings, a field set there, then given back to the default."""
    from pydantic import BaseModel
    from tgzr.orgs.contract import SettingsKeyRef
    from tgzr.orgs.org.modules import Module, SettingsKey

    class Shot(BaseModel):
        fps: float = 24.0

    acme = Module(
        "acme", "1.0.0", publisher="platform", settings=[SettingsKey(SettingsKeyRef[Shot]("acme.shot"), title="Shot")]
    )
    async with admin_env(tmp_path, issuer, [*first_party_modules, acme], monkeypatch) as env:
        await env.sign_in()
        await env.user.open("/adminui/entities")
        await env.user.should_see(marker="settings-acme.shot", retries=50)
        await env.user.should_see("default", marker="setting-origin-acme.shot-fps")
        box = env.user.find(marker="setting-acme.shot-fps")
        box.clear()
        box.type("25")
        env.user.find(marker="setting-set-acme.shot-fps").click()
        await env.user.should_see(marker="setting-reset-acme.shot-fps", retries=50)
        await env.user.should_see("set here", marker="setting-origin-acme.shot-fps")
        assert env.org.queries.run(system_principal("t"), "settings", "effective", {"key": "acme.shot"}).values == {
            "fps": 25.0
        }
        env.user.find(marker="setting-reset-acme.shot-fps").click()
        await env.user.should_see("default", marker="setting-origin-acme.shot-fps", retries=50)


async def test_services_page_shows_the_reactors_health(env):
    """headless.md: heartbeats shown in the admin UI."""
    from org_conftest import add_service, service_client_id
    from tgzr.orgs.contract.builtins.reactors import ReactorHeartbeat
    from tgzr.orgs.org.auth import Principal
    from tgzr.orgs.org.builtin.reactors import record_heartbeat
    from tgzr.orgs.org.service_tokens import ORG_ISSUER

    sid = add_service(env.org, "bridge-client")
    for name in ("bridge", "quiet"):
        payload = {
            "name": name,
            "package": "acme.bridge",
            "version": "1.2.0",
            "publisher": "platform",
            "service_id": sid,
        }
        env.org.commands.execute(ADMIN, "org.Reactor", "declare", payload)
    env.org.catch_up()
    principal = Principal(issuer=ORG_ISSUER, subject=service_client_id("bridge-client"), app="bridge", kind="service")
    record_heartbeat(env.org, principal, "bridge", ReactorHeartbeat(position=0, version="1.2.1"))
    await env.sign_in()
    await env.user.open("/adminui/services")
    await env.user.should_see(marker="reactor-bridge", retries=50)
    await env.user.should_see("online", marker="reactor-health-bridge")
    await env.user.should_see("never seen", marker="reactor-health-quiet")
    await env.user.should_see("acme.bridge 1.2.1")


def _icon_name(env, marker: str) -> str:
    [icon] = env.user.find(marker=marker).elements
    return icon.props["name"]


async def test_entities_page_sets_and_edits_a_type_icon(env):
    from tgzr.orgs.org.builtin.entities import type_id

    await env.sign_in()
    await env.user.open("/adminui/entities")
    await env.user.should_see(marker="entity-types")
    env.user.find(marker="new-type-name").type("show")
    env.user.find(marker="new-type-title").type("Show")
    env.user.find(marker="new-type-icon").type("movie")
    env.user.find(marker="new-type-parents").type("org")
    env.user.find(marker="new-type-define").click()
    await env.user.should_see(marker="type-icon-show", retries=50)
    assert _icon_name(env, "type-icon-show") == "movie"
    # Set outside the form: the edit must keep it.
    schema = {"type": "object", "properties": {"fps": {"type": "integer"}}}
    payload = {"title": "Show", "icon": "movie", "allowed_parents": ["org"], "attributes_schema": schema}
    env.org.commands.execute(ADMIN, "entities.EntityType", "update", payload, type_id("show"))

    env.user.find(marker="edit-type-show").click()
    await env.user.should_see(marker="edit-type-icon")
    env.user.find(marker="edit-type-icon").clear().type("theaters")
    env.user.find(marker="edit-type-title").clear().type("Series")
    env.user.find(marker="edit-type-save").click()
    await env.user.should_see("show: Series (under org)", marker="type-show", retries=50)
    assert _icon_name(env, "type-icon-show") == "theaters"
    [row] = [t for t in env.org.queries.run(ADMIN, "entities", "types", {}) if t.name == "show"]
    assert (row.icon, row.title, row.attributes_schema) == ("theaters", "Series", schema)


# -- Access page (V3-D16) ---------------------------------------------------------------


async def test_access_page_grants_revokes_and_overrides_bindings(env):
    await env.sign_in()
    await env.user.should_see(marker="nav-access")
    await env.user.open("/adminui/access")
    await env.user.should_see(marker="access-holders")
    env.user.find(marker="grant-relation").type("member")
    env.user.find(marker="grant-subject").type("group:layout#member")
    env.user.find(marker="grant-submit").click()
    await env.user.should_see(marker="holder-member-group:layout#member", retries=50)
    env.user.find(marker="revoke-member-group:layout#member").click()
    await env.user.should_not_see(marker="holder-member-group:layout#member", retries=50)
    env.user.find(marker="grant-relation").type("boss")
    env.user.find(marker="grant-subject").type("group:layout#member")
    env.user.find(marker="grant-submit").click()
    await _until(lambda: "boss" in env.user.find(marker="access-error").elements.pop().text)
    # The picker fills the subject: every member, members who signed in, services.
    env.user.find(marker="grant-pick").elements.pop().set_value("org:self#member")
    await _until(lambda: env.user.find(marker="grant-subject").elements.pop().value == "org:self#member")
    env.user.find(marker="grant-subject").clear().type("user:https://id.example.net|*")
    env.user.find(marker="grant-relation").clear().type("member")
    env.user.find(marker="grant-submit").click()
    await _until(lambda: "for every member" in env.user.find(marker="access-error").elements.pop().text)
    env.user.find(marker="binding-permission").type("tasks:read")
    env.user.find(marker="binding-json").type('{"entity": ["editor"]}')
    env.user.find(marker="binding-apply").click()
    await _until(lambda: '"editor"' in env.user.find(marker="binding-tasks:read").elements.pop().text)


# -- links, publishers, open membership (cross-org.md, V3-D38) ----------------------------------

INCOMING = "c0ffee00-0000-4000-8000-000000000001"


async def test_links_and_publishers_need_their_permissions(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-links")
    await env.user.should_not_see(marker="nav-publishers")
    for page in ("links", "publishers"):
        await env.user.open(f"/adminui/{page}")
        await env.user.should_see(marker="forbidden")


async def test_links_page_accepts_an_incoming_request_and_saves_the_policy(env):
    define = {"name": "project", "title": "Project", "allowed_parents": ["org"]}
    env.org.commands.execute(ADMIN, "entities.EntityType", "define", define)
    project = env.org.commands.execute(
        ADMIN, "entities.Entity", "create", {"type": "project", "code": "P"}
    ).aggregate_id
    record = {
        "link_id": INCOMING,
        "requester_url": "http://127.0.0.1:9",  # nobody there: the requester is told later (refresh)
        "requester_name": "Studio",
        "issuer": "https://issuer.test",
        "connections": ["points_client"],
    }
    env.org.commands.execute(system_principal("links", ("links:*",)), "links.Link", "record_incoming", record)
    await env.sign_in()
    await env.user.should_see(marker="nav-links")
    await env.user.open("/adminui/links")
    await env.user.should_see(marker="links-no-address", retries=20)
    env.org.settings.public_url = "http://127.0.0.1:1"
    await env.user.open("/adminui/links")
    await env.user.should_see(marker="links-address", retries=20)
    await env.user.should_see(marker=f"link-{INCOMING}", retries=20)
    env.user.find(marker=f"accept-relations-{INCOMING}").type(f"entity:{project}#viewer")
    env.user.find(marker=f"accept-{INCOMING}").click()

    def established() -> bool:
        env.org.link_book.refresh(blocking=True)
        link = env.org.link_book.get(INCOMING)
        return link is not None and link.state == "established"

    await _until(established, timeout=10)
    grants = env.org.link_book.get(INCOMING).grants
    assert [(g.object, g.relation) for g in grants.relations] == [(f"entity:{project}", "viewer")]
    assert [c.for_app for c in grants.connections] == ["points_client"]
    # Asking an org that is not there shows why.
    env.user.find(marker="link-target").type("http://127.0.0.1:11")
    env.user.find(marker="link-request").click()
    await _until(lambda: "cannot be reached" in (env.user.find(marker="links-error").elements.pop().text), timeout=10)
    # The auto-accept policy: any org, with a default relation.
    policy = await _el(env, "policy-auto")
    policy.value = "*"
    (await _el(env, "policy-relations")).value = f"entity:{project}#contributor"
    env.user.find(marker="policy-save").click()

    def saved() -> bool:
        pol = env.org.queries.run(ADMIN, "links", "policy", {}, env.org.store.max_position() or None)
        return pol.auto_accept == ["*"] and len(pol.default_grants.relations) == 1

    await _until(saved, timeout=5)


async def test_links_page_confirms_a_request_with_a_code(env):
    """Both sides on one page: the code to tell, and the request that needs one."""
    from tgzr.orgs.org.builtin.links import hash_code

    system = system_principal("links", ("links:*",))
    out = "c0ffee00-0000-4000-8000-000000000002"
    asked = {"link_id": out, "target_url": "https://b.test", "peer_issuer": "https://issuer.test", "by_code": True}
    env.org.commands.execute(system, "links.Link", "record_outgoing", asked)
    env.org.commands.execute(system, "links.Link", "record_code", {"code": "K7MR-42PX"}, out)
    record = {
        "link_id": INCOMING,
        "requester_url": "https://studio.test",
        "requester_name": "Studio",
        "issuer": "https://issuer.test",
        "key": env.org.service_tokens.public_key,
        "code_hash": hash_code(INCOMING, "ABCD-EFGH"),
    }
    env.org.commands.execute(system, "links.Link", "record_incoming", record)
    await env.sign_in()
    await env.user.should_see(marker="nav-links")
    await env.user.open("/adminui/links")
    await env.user.should_see(marker=f"link-code-{out}", retries=20)
    await env.user.should_see("K7MR-42PX")
    await env.user.should_not_see(marker=f"accept-code-{out}")
    await env.user.should_see(marker=f"link-unproven-{INCOMING}")
    await env.user.should_not_see(marker=f"link-code-{INCOMING}")

    def error() -> str:
        return env.user.find(marker="links-error").elements.pop().text

    env.user.find(marker=f"accept-{INCOMING}").click()
    await _until(lambda: "needs the code" in error(), timeout=10)
    env.user.find(marker=f"accept-code-{INCOMING}").type("K7MR-42PX")
    env.user.find(marker=f"accept-{INCOMING}").click()
    await _until(lambda: "not the code of this request" in error(), timeout=10)
    (await _el(env, f"accept-code-{INCOMING}")).value = "abcd efgh"
    env.user.find(marker=f"accept-{INCOMING}").click()

    def established() -> bool:
        env.org.link_book.refresh(blocking=True)
        return env.org.link_book.get(INCOMING).state == "established"

    await _until(established, timeout=10)
    await env.user.should_not_see(marker=f"refresh-{INCOMING}")  # that org cannot be called


async def test_publishers_page_sets_and_resets_the_policy(env):
    await env.sign_in()
    await env.user.should_see(marker="nav-publishers")
    await env.user.open("/adminui/publishers")
    await env.user.should_see(marker="publishers-default", retries=20)
    env.user.find(marker="publisher-add").click()
    await env.user.should_see(marker="publisher-name-1", retries=20)
    env.user.find(marker="publisher-name-1").type("studio-a")
    env.user.find(marker="publisher-url-1").type("https://pkgs.studio-a.example/simple")
    env.user.find(marker="publishers-save").click()

    def policy() -> Any:
        return env.org.queries.run(ADMIN, "org", "publisher_policy", {}, env.org.store.max_position() or None)

    await _until(lambda: not policy().default, timeout=5)
    assert policy().accepted["studio-a"] == "https://pkgs.studio-a.example/simple"
    await env.user.should_see(marker="publishers-reset", retries=20)
    env.user.find(marker="publishers-reset").click()
    await _until(lambda: policy().default, timeout=5)


async def test_members_page_turns_open_membership_on(env, issuer):
    from org_conftest import sync_access

    add_member(env.org, "r", "reader")  # the group 'reader' exists
    await env.sign_in()
    await env.user.open("/adminui/members")
    await env.user.should_see(marker="open-membership", retries=20)
    (await _el(env, "open-membership-open")).value = True
    (await _el(env, "open-membership-groups")).value = ["reader"]
    env.user.find(marker="open-membership-save").click()

    def policy() -> Any:
        return env.org.queries.run(ADMIN, "org", "membership_policy", {}, env.org.store.max_position() or None)

    await _until(lambda: policy().open, timeout=5)
    assert policy().groups == ["reader"]
    r = await env.http.get("/me", headers=bearer(issuer.token(sub="walk-in")))
    assert r.status_code == 200
    sync_access(env.org)  # the policy's group tuples, written at activation
    r = await env.http.get("/me", headers=bearer(issuer.token(sub="walk-in")))
    assert r.json()["groups"] == ["reader"]


async def test_secrets_need_secrets_admin(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-secrets")
    await env.user.open("/adminui/secrets")
    await env.user.should_see(marker="forbidden")


async def test_a_double_click_creates_one_secret(env):
    from tgzr.orgs.eventstore import EventFilter

    env.org.seed_access()
    await env.sign_in()
    await env.user.open("/adminui/secrets")
    await env.user.should_see(marker="secret-create", retries=20)
    env.user.find(marker="secret-name").type("partner-ftp")
    env.user.find(marker="secret-new-value").type("v")
    create = env.user.find(marker="secret-create")
    create.click()
    create.click()
    await env.user.should_see("a secret named 'partner-ftp' exists", retries=50)
    created = EventFilter.of(event_types=["secrets.Secret.Created"])
    assert len(env.org.store.read(after=0, limit=10, filter=created)) == 1
    env.org.catch_up()
    assert env.org.followers.status()["secrets.secrets"]["status"] == "running"


async def test_secrets_create_grant_rotate_delete(env):
    """V3-D62: a value is typed once and never shown; grants per secret; a new value."""
    from tgzr.orgs.org.builtin.secrets import find, read_value

    env.org.seed_access()
    await env.sign_in()
    await env.user.should_see(marker="nav-secrets")
    await env.user.open("/adminui/secrets")
    await env.user.should_see(marker="no-secrets")
    env.user.find(marker="secret-name").type("partner-ftp")
    env.user.find(marker="secret-description").type("the partner's FTP password")
    env.user.find(marker="secret-new-value").type("hunter2")
    env.user.find(marker="secret-create").click()
    await env.user.should_see(marker="secret-partner-ftp", retries=50)
    await env.user.should_see("Only org admins")
    await env.user.should_not_see("hunter2")
    assert read_value(env.org, "partner-ftp") == "hunter2"

    env.user.find(marker="secret-grant-who-partner-ftp").elements.pop().value = "org:self#member"
    env.user.find(marker="secret-grant-partner-ftp").click()
    await env.user.should_see("Every member (org:self#member)", retries=50)

    env.user.find(marker="secret-value-partner-ftp").type("correct horse")
    env.user.find(marker="secret-set-partner-ftp").click()
    await _until(lambda: read_value(env.org, "partner-ftp") == "correct horse")

    env.user.find(marker="secret-delete-partner-ftp").click()
    await _until(lambda: find(env.org, "partner-ftp") is None)


async def test_blobs_need_org_blobs_read(env):
    add_member(env.org, "m", "member")
    await env.sign_in(sub="m")
    await env.user.should_see("Overview")
    await env.user.should_not_see(marker="nav-blobs")
    await env.user.open("/adminui/blobs")
    await env.user.should_see(marker="forbidden")


async def test_blobs_page_says_when_blobs_are_off(env):
    await env.sign_in()  # alice, an admin; this org has no blob store
    await env.user.open("/adminui/blobs")
    await env.user.should_see(marker="blobs-off", retries=50)


def _store_blob(org: Any, data: bytes, obj: str) -> str:
    w = org.blobs.begin()
    w.write(data)
    ref = w.commit("text/plain")
    org.blob_links.link(ref.sha256, "blobtest.files", obj, "module", ref.size, ref.content_type)
    return ref.sha256


async def test_blobs_page_shows_the_store_and_finds_links(tmp_path, issuer, first_party_modules, monkeypatch):
    from tgzr.orgs.org.modules import BlobPurpose, Module

    blobtest = Module(
        namespace="blobtest",
        version="1.0.0",
        publisher="platform",
        permissions={"blobtest:write": {"entity": "contributor"}, "blobtest:read": {"entity": "viewer"}},
        blob_purposes={"files": BlobPurpose(write="blobtest:write", read="blobtest:read")},
    )
    async with admin_env(
        tmp_path,
        issuer,
        [*first_party_modules, blobtest],
        monkeypatch,
        blob_store="local",
        blob_dir=str(tmp_path / "blobs"),
    ) as env:
        one = _store_blob(env.org, b"one", "entity:aaa")
        _store_blob(env.org, b"two", "entity:bbb")
        await env.sign_in()
        await env.user.should_see(marker="nav-blobs")
        await env.user.open("/adminui/blobs")
        await env.user.should_see(marker="blob-reachable", retries=50)
        await env.user.should_see("2 linked blobs, 6 B, in 2 links", marker="blob-totals")
        await env.user.should_see(marker="blob-purposes")
        (purposes,) = env.user.find(marker="blob-purposes").elements
        assert [(r["purpose"], r["links"], r["size"]) for r in purposes.rows] == [("blobtest.files", 2, "6 B")]
        await env.user.should_see("1–2 of 2", marker="blob-links-range")
        env.user.find(marker="blob-search").type(one[:10])
        env.user.find(marker="blob-search-go").click()
        await env.user.should_see("1–1 of 1", marker="blob-links-range", retries=50)
        (links,) = env.user.find(marker="blob-links").elements
        assert [(r["object"], r["sha"], r["content_type"]) for r in links.rows] == [("entity:aaa", one, "text/plain")]
        env.user.find(marker="blob-search").clear()
        env.user.find(marker="blob-search").type("nothing-here")
        env.user.find(marker="blob-search-go").click()
        await env.user.should_see(marker="blob-links-none", retries=50)


async def test_blobs_page_shows_an_unreachable_bucket(tmp_path, issuer, first_party_modules, monkeypatch):
    from moto import mock_aws
    from tgzr.libs.s3 import client

    with mock_aws():
        s3 = client("s3", access_key_id="k", secret_access_key="s", region="us-east-1")
        s3.create_bucket(Bucket="org-blobs")
        async with admin_env(
            tmp_path,
            issuer,
            first_party_modules,
            monkeypatch,
            blob_store="s3",
            blob_dir=str(tmp_path / "blobs"),
            blob_s3_bucket="org-blobs",
            blob_s3_region="us-east-1",
            blob_s3_access_key_id="k",
            blob_s3_secret_access_key="s",
        ) as env:
            await env.sign_in()
            await env.user.open("/adminui/blobs")
            await env.user.should_see(marker="blob-reachable", retries=50)
            await env.user.should_see("org-blobs", marker="blob-setting-bucket")
            await env.user.should_see(marker="blob-links-none")
            s3.delete_bucket(Bucket="org-blobs")  # lost while the org runs
            env.user.find(marker="blob-check").click()
            await env.user.should_see(marker="blob-unreachable", retries=50)
            await env.user.should_see("org-blobs", marker="blob-error")
