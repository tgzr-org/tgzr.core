"""Admin UI (D38): NiceGUI mounted at ``/adminui`` when ``ADMIN_UI=true``.

* One ``root()`` page holds the header, the drawer and ``ui.sub_pages``.
* Sign-in is the OIDC authorization code flow with PKCE (S256) through the
  org's public client (``ADMIN_OIDC_CLIENT_ID``, default ``OIDC_CLIENT_ID``).
  The provider redirects to ``<org>/adminui/callback``.
* Tokens stay on the server, in ``app.storage.user`` (keyed by a signed
  browser-id cookie). Every page build re-validates the access token with the
  org's own :class:`~tgzr.orgs.org.auth.Authenticator`, so the UI applies exactly
  the API's checks and permissions (fail closed).
* Pages: Overview (any member), Events
  (``org:events:read``), Entities and Access (M3), Followers, Services
  (``org:services:admin``, V3-D12), Members
  (``org:members:admin``, D52; with open membership, V3-D38), Links
  (``links:admin``: requests, accept, refuse, revoke, the auto-accept policy;
  cross-org.md), Publishers (``org:publishers:admin``, V3-D26) and Modules
  (``org:modules:admin``, D47).
* A valid sign-in without an active membership (D52) is refused with the
  reason, on the sign-in page.
  Only what operating the org needs.
* Modules requests changes through the built-in ``org`` module's
  ``org.ModuleChange`` command; the supervisor applies them while the org is
  stopped, so the page loses its connection and reloads once the org is back.
* Roles and Members are the built-in ``org`` module's pages: a remote_ui document fetched
  from ``/pages/org/admin`` and rendered by ``RemoteRenderer``. The document
  and its actions go through the org's HTTP API in-process, with the signed-in
  user's access token, so the API's checks apply unchanged.

NiceGUI keeps one UI app per process, so one org per process.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from pydantic import ValidationError
from sqlalchemy import select
from tgzr.orgs.connect import discover, pkce_pair, token_request

try:
    from nicegui import app as nicegui_app
    from nicegui import run, ui
    from nicegui.storage import Storage
except ImportError as e:  # pragma: no cover - depends on the environment
    raise ImportError("ADMIN_UI=true needs NiceGUI: install 'tgzr.orgs.org[admin-ui]'") from e

from tgzr.orgs.org.auth import (
    PERM_BLOBS_READ,
    PERM_EVENTS_READ,
    PERM_FOLLOWERS_ADMIN,
    PERM_SERVICES_ADMIN,
    AuthError,
    Forbidden,
    NotAMember,
    Principal,
)
from tgzr.orgs.org.builtin.edge_requirements import EdgeQuery, EdgeRequirements
from tgzr.orgs.org.builtin.links import PERM_ADMIN as PERM_LINKS_ADMIN
from tgzr.orgs.org.builtin.module_changes import PERM_MODULES_ADMIN, ModuleChange
from tgzr.orgs.org.builtin.publisher_policy import PERM_POLICY_ADMIN as PERM_PUBLISHERS_ADMIN
from tgzr.orgs.org.builtin.secrets import PERM_ADMIN as PERM_SECRETS_ADMIN
from tgzr.orgs.org.members import PERM_MEMBERS_ADMIN
from tgzr.orgs.org.module_ops import ModuleOps, OpResult, split_requirements, supervisor_pid
from tgzr.orgs.org.modules.api import CommandRejected
from tgzr.orgs.org.modules.catalog import UpdateChecker, UpdateInfo
from tgzr.orgs.org.settings import OIDC_SCOPES

if TYPE_CHECKING:
    from fastapi import FastAPI
    from tgzr.orgs.org.org import Org

log = logging.getLogger("tgzr.orgs.org.ui.admin")

MOUNT_PATH = "/adminui"
EVENTS_PAGE = 100
_ORG: Org | None = None
_APP: FastAPI | None = None
_API: httpx.AsyncClient | None = None
_OIDC_META: dict[str, Any] | None = None


class AdminUIError(RuntimeError):
    pass


# -- mounting -------------------------------------------------------------------


def mount(app: FastAPI, org: Org) -> None:
    """Attach the admin UI to the org's FastAPI app."""
    global _ORG, _APP, _API, _OIDC_META
    s = org.settings
    if s.admin_ui_storage_secret is None:
        raise AdminUIError(
            "ADMIN_UI=true needs secrets/admin_ui_storage_secret "
            "(any long random string, e.g. 'python -c \"import secrets; print(secrets.token_urlsafe(32))\"')"
        )
    _ORG = org
    _APP = app
    _API = None
    _OIDC_META = None
    storage = Path(s.admin_ui_storage_dir)
    storage.mkdir(parents=True, exist_ok=True, mode=0o700)
    Storage.path = storage.resolve()
    ui.run_with(
        app,
        root=root,
        mount_path=MOUNT_PATH,
        title=f"{s.name} org",
        storage_secret=s.admin_ui_storage_secret.get_secret_value(),
        show_welcome_message=False,
    )
    log.info("admin UI mounted at %s", MOUNT_PATH)


def org() -> Org:
    if _ORG is None:  # pragma: no cover
        raise AdminUIError("admin UI is not mounted")
    return _ORG


# -- OIDC -------------------------------------------------------------------------


def _http() -> httpx.Client:
    """HTTP client for the identity provider (tests replace it)."""
    return httpx.Client(timeout=10)


def _redirect(url: str) -> None:
    """Send the browser to the provider (tests replace it)."""
    ui.navigate.to(url)


def _client_id() -> str:
    s = org().settings
    return s.admin_oidc_client_id or s.oidc_client_id


def _oidc_meta() -> dict[str, Any]:
    global _OIDC_META
    if _OIDC_META is None:
        with _http() as http:
            _OIDC_META = discover(org().settings.oidc_issuer, http)
    return _OIDC_META


def _token_request(form: dict[str, str]) -> dict[str, Any]:
    with _http() as http:
        t = token_request(_oidc_meta(), form, http)
    return {"access": t.access_token, "refresh": t.refresh_token, "expires_at": t.expires_at}


def _redirect_uri() -> str:
    s = org().settings
    base = s.public_url or str(ui.context.client.request.base_url)
    return base.rstrip("/") + MOUNT_PATH + "/callback"


def authorization_url() -> str:
    """Start a sign-in: remember PKCE verifier and state, return the provider URL."""
    s = org().settings
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    redirect_uri = _redirect_uri()
    nicegui_app.storage.user["login"] = {"state": state, "verifier": verifier, "redirect_uri": redirect_uri}
    params = {
        "response_type": "code",
        "client_id": _client_id(),
        "redirect_uri": redirect_uri,
        "scope": " ".join(OIDC_SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if s.oidc_audience:
        params["audience"] = s.oidc_audience
    return f"{_oidc_meta()['authorization_endpoint']}?{urllib.parse.urlencode(params)}"


# -- the org's own API (remote_ui pages) ----------------------------------------------


async def _raise_with_detail(response: httpx.Response) -> None:
    """Show the API's ``detail`` (e.g. why a command was rejected), not just the status."""
    if response.is_error:
        await response.aread()
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise AdminUIError(f"{response.status_code}: {detail}")


def _api() -> httpx.AsyncClient:
    """The org's HTTP API, in-process."""
    global _API
    if _API is None:
        if _APP is None:  # pragma: no cover
            raise AdminUIError("admin UI is not mounted")
        _API = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_APP),
            base_url="http://org",
            event_hooks={"response": [_raise_with_detail]},
        )
    return _API


async def _bearer() -> dict[str, str]:
    """The signed-in user's access token, refreshed when needed."""
    if await current_principal() is None:
        raise AdminUIError("your session ended: sign in again")
    return {"Authorization": f"Bearer {_session()['access']}"}


# -- session ----------------------------------------------------------------------


def _session() -> dict[str, Any]:
    return nicegui_app.storage.user  # type: ignore[return-value]


def clear_session() -> None:
    s = _session()
    for k in ("access", "refresh", "expires_at", "login"):
        s.pop(k, None)


async def _authenticate(token: str) -> Principal:
    return await run.io_bound(org().authenticator.authenticate, token)


async def current_principal() -> Principal | None:
    """The signed-in user, re-validated on every call; None if not signed in."""
    s = _session()
    if not s.get("access"):
        return None
    if float(s.get("expires_at", 0)) - 30 < time.time():
        if not s.get("refresh"):
            clear_session()
            return None
        try:
            s.update(
                await run.io_bound(
                    _token_request,
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": s["refresh"],
                        "client_id": _client_id(),
                    },
                )
            )
        except Exception as e:
            log.info("admin UI: refresh failed: %s", e)
            clear_session()
            return None
    try:
        return await _authenticate(s["access"])
    except AuthError as e:
        log.info("admin UI: token refused: %s", e)
        clear_session()
        return None
    except NotAMember as e:  # suspended or removed since sign-in (D52)
        log.info("admin UI: not a member: %s", e)
        clear_session()
        s["refused"] = _not_a_member(e)
        return None


def _not_a_member(e: NotAMember) -> str:
    return f"This org refused your sign-in: {e}."


# -- pages ------------------------------------------------------------------------


async def root() -> None:
    shell = Shell()
    ui.context.client.tgzr_shell = shell  # type: ignore[attr-defined]
    shell.show(await current_principal())
    with ui.column().classes("w-full p-4"):
        # Routes are relative to the mount path (NiceGUI strips it).
        ui.sub_pages(
            {
                "/": overview,
                "/events": events,
                "/followers": followers,
                "/entities": entities_page,
                "/access": access_page,
                "/services": services,
                "/secrets": secrets_page,
                "/blobs": blobs_page,
                "/links": links_page,
                "/publishers": publishers_page,
                "/members": members,
                "/modules": modules,
                "/login": login,
                "/callback": callback,
            }
        )


class Shell:
    """Header and drawer, built once per page load and updated on sign-in/out."""

    def __init__(self) -> None:
        with ui.header().classes("items-center justify-between px-4 py-2") as self.header:
            with ui.row().classes("items-center gap-2"):
                ui.button(icon="menu", on_click=lambda: self.drawer.toggle()).props("flat round dense color=white")
                ui.label(f"{org().settings.name} org").classes("text-lg font-medium")
            with ui.row().classes("items-center gap-2"):
                self.whoami = ui.label("").mark("whoami")
                ui.button("Sign out", on_click=self.sign_out).props("flat color=white").mark("sign-out")
        with ui.left_drawer(value=False) as self.drawer:
            self.nav = ui.column().classes("w-full")

    def show(self, p: Principal | None) -> None:
        self.header.set_visibility(p is not None)
        self.drawer.value = p is not None
        self.whoami.set_text(f"signed in as {p.subject}" if p else "")
        self.nav.clear()
        if p is not None:
            with self.nav:
                ui.link("Overview", "/").mark("nav-overview")
                if org().allows(p, PERM_EVENTS_READ):
                    ui.link("Events", "/events").mark("nav-events")
                if org().allows(p, "entities:read"):
                    ui.link("Entities", "/entities").mark("nav-entities")
                if org().allows(p, "access:admin"):
                    ui.link("Access", "/access").mark("nav-access")
                if org().allows(p, PERM_FOLLOWERS_ADMIN):
                    ui.link("Followers", "/followers").mark("nav-followers")
                if org().allows(p, PERM_SERVICES_ADMIN):
                    ui.link("Services", "/services").mark("nav-services")
                if org().allows(p, PERM_SECRETS_ADMIN):
                    ui.link("Secrets", "/secrets").mark("nav-secrets")
                if org().allows(p, PERM_BLOBS_READ):
                    ui.link("Blobs", "/blobs").mark("nav-blobs")
                if org().allows(p, PERM_MEMBERS_ADMIN):
                    ui.link("Members", "/members").mark("nav-members")
                if org().allows(p, PERM_LINKS_ADMIN):
                    ui.link("Links", "/links").mark("nav-links")
                if org().allows(p, PERM_PUBLISHERS_ADMIN):
                    ui.link("Publishers", "/publishers").mark("nav-publishers")
                if org().allows(p, PERM_MODULES_ADMIN):
                    ui.link("Modules", "/modules").mark("nav-modules")

    def sign_out(self) -> None:
        clear_session()
        self.show(None)
        end = (_OIDC_META or {}).get("end_session_endpoint")
        if end:
            _redirect(f"{end}?{urllib.parse.urlencode({'client_id': _client_id()})}")
        else:
            ui.navigate.to("/login")


def _shell() -> Shell | None:
    return getattr(ui.context.client, "tgzr_shell", None)


async def _guard() -> Principal | None:
    """The signed-in member's principal, else go to login."""
    p = await current_principal()
    if p is None:
        ui.navigate.to("/login")
        return None
    return p


async def login() -> None:
    if await current_principal() is not None:
        ui.navigate.to("/")
        return
    with ui.column().classes("w-full items-center justify-center min-h-[60vh]"):
        with ui.card().classes("w-96 p-6 gap-4 items-center"):
            ui.label(f"{org().settings.name} org").classes("text-xl")
            ui.label("Administration").classes("opacity-70")
            error = ui.label(_session().pop("refused", "")).classes("text-negative").mark("login-error")

            async def start() -> None:
                try:
                    await run.io_bound(_oidc_meta)  # discovery may do I/O
                    url = authorization_url()
                except Exception as e:
                    error.set_text(f"Identity provider unavailable: {e}")
                    return
                _redirect(url)

            ui.button("Sign in", on_click=start).classes("w-full").mark("sign-in")


async def callback(code: str = "", state: str = "", error: str = "", error_description: str = "") -> None:
    s = _session()
    pending = s.pop("login", None)
    problem = ""
    if error:
        problem = f"{error}: {error_description}"
    elif not pending or not state or not secrets.compare_digest(state, pending.get("state", "")):
        problem = "state mismatch (possible CSRF); sign-in aborted"
    elif not code:
        problem = "no authorization code"
    if not problem:
        try:
            tokens = await run.io_bound(
                _token_request,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": pending["redirect_uri"],
                    "client_id": _client_id(),
                    "code_verifier": pending["verifier"],
                },
            )
            await _authenticate(tokens["access"])
        except AuthError as e:
            problem = f"this org refused the token: {e}"
        except NotAMember as e:
            problem = _not_a_member(e)
        except Exception as e:
            problem = f"sign-in failed: {e}"
        else:
            s.update(tokens)
            shell = _shell()
            if shell is not None:
                shell.show(await current_principal())
            ui.navigate.to("/")
            return
    with ui.card().classes("w-96 p-6 mx-auto mt-16 gap-3"):
        ui.label("Sign-in failed").classes("text-xl")
        ui.label(problem).classes("text-negative").mark("login-error")
        ui.link("Try again", "/login")


async def overview() -> None:
    p = await _guard()
    if p is None:
        return
    n = org()
    info = n.info()
    health = await run.io_bound(n.health)
    head = await run.io_bound(n.store.max_position)
    degraded = health["status"] != "ok"
    ui.label("Overview").classes("text-2xl")
    with ui.row().classes("gap-8"):
        with ui.column().classes("gap-1"):
            ui.label(f"Organization: {info['organization']}")
            ui.label(f"tgzr.orgs.org {info['version']} (module API {info['module_api']})")
            ui.label(f"Log position: {head}").mark("log-position")
            ui.label(f"Health: {'degraded' if degraded else 'ok'}").classes(
                "text-negative" if degraded else "text-positive"
            ).mark("health")
        with ui.column().classes("gap-1"):
            auth = info["auth"]
            ui.label(f"Issuer: {auth['issuer']}")
            ui.label(f"Audience: {auth['audience']}")
            ui.label(f"Client id: {auth['client_id']}")
    ui.label("Modules").classes("text-lg mt-4")
    ui.table(
        columns=[
            {"name": c, "label": c.capitalize(), "field": c, "align": "left"}
            for c in ("namespace", "version", "publisher")
        ],
        rows=[{k: m.get(k, "") for k in ("namespace", "version", "publisher")} for m in info["modules"]],
        row_key="namespace",
    ).classes("w-full").mark("modules")
    ui.label("Followers (projections and reactions)").classes("text-lg mt-4")
    ui.table(
        columns=[
            {"name": "name", "label": "Name", "field": "name", "align": "left"},
            {"name": "position", "label": "Position", "field": "position"},
            {"name": "error", "label": "Error", "field": "error", "align": "left"},
        ],
        rows=[
            {
                "name": k,
                "position": v["position"],
                "error": v["last_error"] or ("halted" if v["status"] == "halted" else ""),
            }
            for k, v in health["followers"].items()
        ],
        row_key="name",
    ).classes("w-full").mark("status")


async def entities_page() -> None:
    """Entity types and the entity tree (V3-D15): browse, create, archive."""
    from tgzr.orgs.org.builtin.entities import PERM_ADMIN as ENT_ADMIN
    from tgzr.orgs.org.builtin.entities import PERM_READ as ENT_READ

    DEFAULT_TYPE_ICON = "label"  # what the clients show for a type without an icon

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, ENT_READ):
        ui.label(f"Forbidden: needs {ENT_READ}").classes("text-negative").mark("forbidden")
        return
    n = org()
    state: dict[str, Any] = {"parent": None, "trail": []}
    ui.label("Entities").classes("text-2xl")
    error = ui.label("").classes("text-negative").mark("entity-error")

    def run_query(name: str, params: dict[str, Any]) -> Any:
        # Read your own writes: wait for the projections to reach the log's head.
        return n.queries.run(p, "entities", name, params, n.store.max_position() or None)

    async def execute(aggregate: str, command: str, payload: dict[str, Any], agg_id: str | None = None) -> bool:
        error.set_text("")
        q = await current_principal()
        if q is None:
            return False
        try:
            await run.io_bound(n.commands.execute, q, aggregate, command, payload, agg_id)
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return False
        return True

    def icon_input(value: str = "") -> ui.input:
        """A Material icon name, with its preview (the default icon when empty)."""
        field = ui.input("Icon", value=value).props("hint='A Material icon name, e.g. movie'")
        with field.add_slot("prepend"):
            ui.icon(value or DEFAULT_TYPE_ICON).bind_name_from(
                field, "value", backward=lambda v: v or DEFAULT_TYPE_ICON
            )
        return field

    def parent_names(text: str | None) -> list[str]:
        return [x.strip() for x in (text or "").split(",") if x.strip()]

    def edit_type(t: Any) -> None:
        """Change a type's title, icon and allowed parents. The update replaces the whole
        definition: its current attributes schema and code pattern are sent back unchanged."""
        with ui.dialog() as dialog, ui.card().classes("min-w-96"):
            ui.label(f"Entity type {t.name}").classes("text-lg")
            title = ui.input("Title", value=t.title).classes("w-full").mark("edit-type-title")
            icon = icon_input(t.icon).classes("w-full").mark("edit-type-icon")
            parents = (
                ui.input("Allowed parents (comma separated; 'org' = top level)", value=", ".join(t.allowed_parents))
                .classes("w-full")
                .mark("edit-type-parents")
            )
            dialog_error = ui.label("").classes("text-negative")

            async def save() -> None:
                # Read the type again: what this dialog does not edit may have changed since.
                rows = await run.io_bound(run_query, "types", {})
                now = next((r for r in rows if r.name == t.name), None)
                if now is None:
                    dialog_error.set_text(f"The type {t.name} no longer exists.")
                    return
                payload = {
                    "title": title.value or "",
                    "icon": (icon.value or "").strip(),
                    "allowed_parents": parent_names(parents.value),
                    "attributes_schema": now.attributes_schema,
                    "code_pattern": now.code_pattern,
                }
                if await execute("entities.EntityType", "update", payload, t.id):
                    dialog.close()
                    types_list.refresh()
                else:
                    dialog_error.set_text(error.text)

            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save", icon="save", on_click=save).mark("edit-type-save")
        dialog.on("hide", dialog.delete)
        dialog.open()

    @ui.refreshable
    async def types_list() -> None:
        rows = await run.io_bound(run_query, "types", {})
        ui.label("Entity types").classes("text-lg mt-2")
        with ui.column().classes("gap-1").mark("entity-types"):
            for t in rows:
                parents = ", ".join(t.allowed_parents)
                with ui.row().classes("items-center gap-2"):
                    ui.icon(t.icon or DEFAULT_TYPE_ICON).classes("text-xl").mark(f"type-icon-{t.name}")
                    ui.label(f"{t.name}: {t.title} (under {parents})").mark(f"type-{t.name}")
                    if org().allows(p, ENT_ADMIN):
                        ui.button(icon="edit", on_click=lambda _e=None, t=t: edit_type(t)).props(
                            "flat dense round size=sm"
                        ).tooltip("Edit the type").mark(f"edit-type-{t.name}")

    @ui.refreshable
    async def tree_view() -> None:
        trail = " / ".join(code for _id, code in state["trail"]) or "(org)"
        with ui.row().classes("items-center gap-2"):
            ui.label(f"In: {trail}").classes("font-medium").mark("entity-trail")
            if state["trail"]:
                ui.button(
                    "Up", on_click=lambda: go(state["trail"][-2][0] if len(state["trail"]) > 1 else None, up=True)
                ).props("flat dense").mark("entity-up")
        rows = await run.io_bound(run_query, "children", {"parent_id": state["parent"], "include_archived": True})
        with ui.column().classes("w-full gap-1").mark("entity-children"):
            for r in rows:
                with ui.row().classes("items-center gap-3").mark(f"entity-{r.code}"):
                    ui.button(f"{r.code}", on_click=lambda _, r=r: go(r.id, code=r.code)).props("flat dense no-caps")
                    ui.label(f"{r.type} {r.name}" + (" (archived)" if r.archived else "")).classes("text-sm")

                    async def copy_id(r: Any = r) -> None:
                        # The object the Access page takes: 'entity:<id>'.
                        ui.clipboard.write(f"entity:{r.id}")
                        ui.notify(f"Copied entity:{r.id}")

                    ui.button("Copy ID", icon="content_copy", on_click=copy_id).props("flat dense").tooltip(
                        f"Copies entity:{r.id}, the object to give the Access page"
                    ).mark(f"copy-id-{r.code}")
                    if not r.archived and org().allows(p, "entities:write", f"entity:{r.id}"):

                        async def archive(r: Any = r) -> None:
                            if await execute("entities.Entity", "archive", {}, r.id):
                                tree_view.refresh()

                        ui.button("Archive", on_click=archive).props("flat dense color=negative").mark(
                            f"archive-{r.code}"
                        )

    @ui.refreshable
    async def settings_view() -> None:
        """The settings keys (V3-D49) at the selected level: each field's effective value and
        where it comes from; Set here (a JSON value) and Reset to inherited."""
        import json

        from tgzr.orgs.org.builtin.settings import PERM_WRITE, declared_keys

        level = state["parent"]
        where = state["trail"][-1][1] if state["trail"] else "the organization"
        ui.label(f"Settings of {where}").classes("text-lg mt-4").mark("settings-title")
        keys = declared_keys(n)
        if not keys:
            ui.label("No installed module declares settings.").classes("opacity-60").mark("settings-none")
            return
        obj = f"entity:{level}" if level else "org:self"
        head = n.store.max_position() or None
        below_top_level = len(state["trail"]) > 1
        for name, key in sorted(keys.items()):
            if key.levels == "top_level" and below_top_level:
                continue  # set on the org root and top-level entities only
            if key.levels == "org" and level:
                continue  # one value for the whole org
            params = {"entity_id": level, "key": name}
            try:
                eff = await run.io_bound(n.queries.run, p, "settings", "effective", params, head)
                levels = await run.io_bound(n.queries.run, p, "settings", "levels", params, head)
            except Forbidden:
                continue
            here = levels[-1].values if levels else {}
            writable = n.decide(p, key.write or PERM_WRITE, obj).allowed
            with ui.card().classes("w-full").mark(f"settings-{name}"):
                ui.label(f"{key.title} ({name})").classes("font-medium")
                for field, value in eff.values.items():
                    source = eff.sources.get(field)
                    origin = "set here" if field in here else (f"from {source.label}" if source else "default")
                    with ui.row().classes("items-center gap-3"):
                        ui.label(field).classes("w-40 font-mono text-sm")
                        box = ui.input(value=json.dumps(value)).props("dense").classes("w-72")
                        box.mark(f"setting-{name}-{field}")
                        ui.label(origin).classes("text-sm opacity-70").mark(f"setting-origin-{name}-{field}")
                        if not writable:
                            box.props("readonly")
                            continue

                        async def set_here(box: Any = box, field: str = field, name: str = name) -> None:
                            try:
                                parsed = json.loads(box.value)
                            except ValueError:
                                error.set_text(f"{field}: not a JSON value (strings need quotes)")
                                return
                            payload = {"entity_id": level, "key": name, "values": {field: parsed}}
                            if await execute("settings.Value", "set", payload):
                                settings_view.refresh()

                        ui.button("Set here", on_click=set_here).props("flat dense").mark(f"setting-set-{name}-{field}")
                        if field in here:

                            async def reset(field: str = field, name: str = name) -> None:
                                payload = {"entity_id": level, "key": name, "fields": [field]}
                                if await execute("settings.Value", "unset", payload):
                                    settings_view.refresh()

                            ui.button("Reset to inherited", on_click=reset).props("flat dense").mark(
                                f"setting-reset-{name}-{field}"
                            )

    def go(entity_id: str | None, code: str | None = None, up: bool = False) -> None:
        if up:
            state["trail"] = state["trail"][:-1]
        elif entity_id is not None and code is not None:
            state["trail"] = [*state["trail"], (entity_id, code)]
        state["parent"] = entity_id
        tree_view.refresh()
        settings_view.refresh()
        new_entity_form.refresh()

    @ui.refreshable
    def new_entity_form() -> None:
        """Creating is decided on the parent (the org at the top level): an editor of an entity
        who is not an admin creates under it."""
        level = state["parent"]
        if not org().allows(p, "entities:write", f"entity:{level}" if level else "org:self"):
            return
        ui.label("New entity here").classes("text-lg mt-4")
        with ui.row().classes("items-end gap-2").mark("new-entity-form"):
            etype = ui.input("Type").mark("new-entity-type")
            code = ui.input("Code").mark("new-entity-code")
            name = ui.input("Name").mark("new-entity-name")

            async def create() -> None:
                payload = {
                    "type": etype.value or "",
                    "code": code.value or "",
                    "name": name.value or "",
                    "parent_id": state["parent"],
                }
                if await execute("entities.Entity", "create", payload):
                    code.value, name.value = "", ""
                    tree_view.refresh()

            ui.button("Create", on_click=create).mark("new-entity-create")

    await types_list()
    ui.label("Tree").classes("text-lg mt-4")
    await tree_view()
    await settings_view()
    new_entity_form()
    if org().allows(p, ENT_ADMIN):
        ui.label("New entity type").classes("text-lg mt-4")
        with ui.row().classes("items-end gap-2"):
            tname = ui.input("Name").mark("new-type-name")
            ttitle = ui.input("Title").mark("new-type-title")
            ticon = icon_input().mark("new-type-icon")
            tparents = ui.input("Allowed parents (comma separated; 'org' = top level)").mark("new-type-parents")

            async def define() -> None:
                payload = {
                    "name": tname.value or "",
                    "title": ttitle.value or "",
                    "icon": (ticon.value or "").strip(),
                    "allowed_parents": parent_names(tparents.value),
                }
                if await execute("entities.EntityType", "define", payload):
                    tname.value, ttitle.value, ticon.value, tparents.value = "", "", "", ""
                    types_list.refresh()

            ui.button("Define", on_click=define).mark("new-type-define")


def _subject_choices(n: Any) -> dict[str, str]:
    """The Access page's picker: subject -> label (every member, members who signed in,
    active services)."""
    from sqlalchemy import select
    from tgzr.orgs.org.builtin.services import org_services

    choices = {"org:self#member": "Every member (org:self#member)"}
    members = [m for m in n.member_book.records() if m.state == "active" and m.issuer and m.subject]
    for m in sorted(members, key=lambda m: (m.name or m.email or m.subject or "").lower()):
        label = m.name or m.email or m.subject
        if m.name and m.email:
            label = f"{m.name} ({m.email})"
        choices[f"user:{m.issuer}|{m.subject}"] = f"Member: {label}"
    with n.read_engine.connect() as conn:
        rows = conn.execute(select(org_services).order_by(org_services.c.name)).all()
    for r in rows:
        if r.state == "active":
            choices[f"service:{r.client_id}"] = f"Service: {r.name}"
    return choices


async def access_page() -> None:
    """Relation tuples and permission bindings (V3-D16): who holds what on an object,
    grant, revoke, override a permission's bindings."""
    import json

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, "access:admin"):
        ui.label("Forbidden: needs access:admin").classes("text-negative").mark("forbidden")
        return
    n = org()
    state: dict[str, Any] = {"object": "org:self"}
    ui.label("Access").classes("text-2xl")
    error = ui.label("").classes("text-negative").mark("access-error")

    async def execute(aggregate: str, command: str, payload: dict[str, Any]) -> bool:
        error.set_text("")
        q = await current_principal()
        if q is None:
            return False
        try:
            await run.io_bound(n.commands.execute, q, aggregate, command, payload)
            await run.io_bound(n.projections.wait_for, ["entities.tree"], n.store.max_position(), 5.0)
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return False
        return True

    # V3-D84: what admins review first, the relations on org:self and what they grant.
    @ui.refreshable
    async def org_relations_view() -> None:
        from tgzr.orgs.contract import NoParams

        rows = await run.io_bound(
            n.queries.run, p, "access", "org_relations", NoParams(), n.store.max_position() or None
        )
        with ui.column().classes("w-full gap-2").mark("org-relations"):
            for r in rows or []:
                with ui.card().classes("w-full").mark(f"org-relation-{r.relation}"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(r.title).classes("font-medium")
                        ui.label(f"org:self#{r.relation}").classes("font-mono text-xs opacity-70")
                        ui.chip(r.module).props("dense outline")
                        if not r.installed:
                            ui.chip("relation not installed", color="warning").props("dense").mark(
                                f"not-installed-{r.relation}"
                            )
                    if r.description:
                        ui.label(r.description).classes("text-sm opacity-70")
                    if r.relation == "admin":
                        grants = "every permission"
                    else:
                        grants = ", ".join(
                            g.permission + (" (override)" if g.overridden else "") for g in r.permissions
                        )
                    ui.label(f"Grants: {grants or 'nothing bound'}").classes("text-sm")
                    with ui.row().classes("items-center gap-1"):
                        for subject in r.holders:

                            async def revoke(rel: str = r.relation, subject: str = subject) -> None:
                                payload = {"object": "org:self", "relation": rel, "subject": subject}
                                if await execute("access.Tuple", "revoke", payload):
                                    org_relations_view.refresh()

                            ui.chip(subject, removable=True, on_value_change=revoke).props("dense").mark(
                                f"holder-{r.relation}-{subject}"
                            )
                        if r.installed:
                            new_subject = (
                                ui.input(placeholder="group:td#member, user:<iss>|<sub>, service:<client id>")
                                .props("dense")
                                .classes("w-80")
                                .mark(f"grant-subject-{r.relation}")
                            )

                            async def grant_to(rel: str = r.relation, field: Any = new_subject) -> None:
                                payload = {
                                    "object": "org:self",
                                    "relation": rel,
                                    "subject": (field.value or "").strip(),
                                }
                                if await execute("access.Tuple", "grant", payload):
                                    org_relations_view.refresh()

                            ui.button(icon="add", on_click=grant_to).props("flat dense round").mark(
                                f"grant-{r.relation}"
                            )

    @ui.refreshable
    async def permissions_view() -> None:
        from tgzr.orgs.contract import NoParams

        rows = await run.io_bound(n.queries.run, p, "access", "permissions", NoParams(), n.store.max_position() or None)
        with ui.column().classes("w-full gap-0").mark("permissions-view"):
            for r in rows or []:
                with ui.row().classes("w-full items-center gap-4 border-b").mark(f"permission-{r.permission}"):
                    ui.label(r.permission).classes("font-mono text-sm w-72")
                    ui.label(f"org: {', '.join(r.org) or '-'}").classes("text-sm w-72")
                    ui.label(f"entity: {', '.join(r.entity) or '-'}").classes("text-sm w-48")
                    if r.overridden:
                        ui.chip("override", color="info").props("dense")

    ui.label("Org relations").classes("text-lg")
    ui.label(
        "Org-level permissions come through relations on org:self, built in or declared by modules. "
        "Org admins hold every permission."
    ).classes("opacity-70")
    await org_relations_view()
    with ui.expansion("Permissions: the relations granting each one").classes("w-full").mark("permissions"):
        await permissions_view()

    ui.label("Tuples on an object").classes("text-lg mt-4")
    with ui.row().classes("items-end gap-2"):
        obj = ui.input("Object", value="org:self").classes("w-96").mark("access-object")

        def show() -> None:
            state["object"] = (obj.value or "org:self").strip()
            holders.refresh()

        ui.button("Show", on_click=show).mark("access-show")

    @ui.refreshable
    async def holders() -> None:
        error.set_text("")
        try:
            rows = await run.io_bound(n.queries.run, p, "access", "who", {"object": state["object"]})
        except (Forbidden, ValidationError, ValueError) as e:
            error.set_text(str(e))
            rows = []
        ui.label(f"Holders of {state['object']}").classes("text-lg mt-2")
        with ui.column().classes("gap-1").mark("access-holders"):
            for h in rows:
                via = f" (from {h.inherited_from})" if h.inherited_from else ""
                with ui.row().classes("items-center gap-3").mark(f"holder-{h.relation}-{h.subject}"):
                    ui.label(f"{h.subject} {h.relation}{via}: {', '.join(h.relations)}").classes("text-sm")
                    if not h.inherited_from:

                        async def revoke(h: Any = h) -> None:
                            payload = {"object": h.object, "relation": h.relation, "subject": h.subject}
                            if await execute("access.Tuple", "revoke", payload):
                                holders.refresh()

                        ui.button("Revoke", on_click=revoke).props("flat dense color=negative").mark(
                            f"revoke-{h.relation}-{h.subject}"
                        )

    await holders()
    ui.label("Grant on this object").classes("text-lg mt-4")
    who = await run.io_bound(_subject_choices, n) or {}  # None: the app is stopping
    with ui.row().classes("items-end gap-2"):
        relation = ui.input("Relation").mark("grant-relation")
        subject = (
            ui.input("Subject (user:<iss>|<sub>, service:<client id>, group:<name>#member, org:self#member)")
            .classes("w-96")
            .mark("grant-subject")
        )
        # Members (once they signed in: their identity is known), services, every member: fills
        # the subject, still editable for groups and usersets.
        ui.select(
            who,
            label="Pick who",
            with_input=True,
            on_change=lambda e: subject.set_value(e.value or subject.value),
        ).classes("w-72").mark("grant-pick")

        async def do_grant() -> None:
            payload = {"object": state["object"], "relation": relation.value or "", "subject": subject.value or ""}
            if await execute("access.Tuple", "grant", payload):
                relation.value, subject.value = "", ""
                holders.refresh()

        ui.button("Grant", on_click=do_grant).mark("grant-submit")

    @ui.refreshable
    def bindings_view() -> None:
        with n.read_engine.connect() as conn:
            b = n.bindings(conn)
        with ui.column().classes("gap-1").mark("access-bindings"):
            for perm in b.permissions():
                eff = {t: list(r) for t, r in b.effective(perm).items()}
                ui.label(f"{perm}: {json.dumps(eff)}").classes("text-sm font-mono").mark(f"binding-{perm}")

    ui.label("Permission bindings").classes("text-lg mt-4")
    bindings_view()
    with ui.row().classes("items-end gap-2"):
        bperm = ui.input("Permission").mark("binding-permission")
        bjson = (
            ui.input('Bindings (JSON, e.g. {"entity": ["editor"]}; empty: reset)').classes("w-96").mark("binding-json")
        )

        async def set_binding() -> None:
            text = (bjson.value or "").strip()
            if not text:
                ok = await execute("access.Binding", "reset", {"permission": bperm.value or ""})
            else:
                try:
                    value = json.loads(text)
                except ValueError as e:
                    error.set_text(f"invalid JSON: {e}")
                    return
                ok = await execute("access.Binding", "set", {"permission": bperm.value or "", "bindings": value})
            if ok:
                bindings_view.refresh()

        ui.button("Apply", on_click=set_binding).mark("binding-apply")


async def followers() -> None:
    """Followers of the log and dead letters (V3-D6): retry, skip, resume, rebuild."""
    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_FOLLOWERS_ADMIN):
        ui.label(f"Forbidden: needs {PERM_FOLLOWERS_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    by = p.actor
    ui.label("Followers").classes("text-2xl")

    async def act(fn: Any, *args: Any, done: str) -> None:
        try:
            await run.io_bound(fn, *args)
        except Exception as e:  # shown, never swallowed
            ui.notify(f"{type(e).__name__}: {e}", type="negative")
        else:
            ui.notify(done, type="positive")
        follower_table.refresh()
        dead_letter_table.refresh()

    @ui.refreshable
    def follower_table() -> None:
        n.store.notifier.refresh()
        for name, st in sorted(n.followers.status().items()):
            with ui.row().classes("items-center gap-4 w-full").mark(f"follower-{name}"):
                ui.label(name).classes("font-mono w-96")
                ui.label(st["kind"]).classes("w-24")
                ui.label(f"position {st['position']}, lag {st['lag']}").classes("w-56")
                ui.label(st["status"]).classes("text-negative" if st["status"] == "halted" else "")
                if st["last_error"]:
                    ui.label(st["last_error"]).classes("text-negative text-sm")
                if st["status"] == "halted":
                    ui.button(
                        "Skip", on_click=lambda _, nm=name: act(n.followers.skip, nm, by, done=f"{nm}: skipped")
                    ).props("dense outline")
                    ui.button(
                        "Resume", on_click=lambda _, nm=name: act(n.followers.resume, nm, done=f"{nm}: resumed")
                    ).props("dense outline")
                if st["kind"] == "projection":
                    ui.button(
                        "Rebuild", on_click=lambda _, nm=name: act(n.followers.rebuild, nm, done=f"{nm}: rebuilt")
                    ).props("dense flat")

    @ui.refreshable
    def dead_letter_table() -> None:
        letters = n.followers.dead_letters()
        ui.label(f"Dead letters ({len(letters)} waiting)").classes("text-lg mt-4").mark("dead-letters")
        for dl in letters:
            with ui.row().classes("items-center gap-4").mark(f"dead-letter-{dl.id}"):
                ui.label(f"#{dl.id} {dl.follower} at position {dl.position} ({dl.attempts} attempts)")
                ui.label(dl.error).classes("text-negative text-sm")
                ui.button(
                    "Retry", on_click=lambda _, i=dl.id: act(n.followers.retry, i, by, done=f"#{i} retried")
                ).props("dense outline")
                ui.button(
                    "Resolve", on_click=lambda _, i=dl.id: act(n.followers.resolve, i, by, done=f"#{i} resolved")
                ).props("dense flat")

    follower_table()
    dead_letter_table()


async def events() -> None:
    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_EVENTS_READ):
        ui.label(f"Forbidden: needs {PERM_EVENTS_READ}").classes("text-negative").mark("forbidden")
        return
    store = org().store
    history: list[int] = []
    state = {"after": 0}
    ui.label("Events").classes("text-2xl")
    with ui.row().classes("items-center gap-2"):
        start = ui.number("From position", value=0, min=0, format="%d").mark("from-position")
        ui.button("Go", on_click=lambda: load(int(start.value or 0), reset=True)).mark("go")
        prev = ui.button("Previous", on_click=lambda: back()).mark("prev")
        nxt = ui.button("Next", on_click=lambda: forward()).mark("next")
    columns = [
        {"name": "position", "label": "Position", "field": "position", "align": "left"},
        {"name": "timestamp", "label": "Time", "field": "timestamp", "align": "left"},
        {"name": "event_type", "label": "Event", "field": "event_type", "align": "left"},
        {"name": "aggregate", "label": "Aggregate", "field": "aggregate", "align": "left"},
        {"name": "actor", "label": "Actor", "field": "actor", "align": "left"},
        {"name": "app", "label": "App", "field": "app", "align": "left"},
    ]
    table = ui.table(columns=columns, rows=[], row_key="position").classes("w-full").mark("events")
    table.add_slot(
        "body",
        r"""
        <q-tr :props="props" @click="props.expand = !props.expand" class="cursor-pointer">
            <q-td v-for="col in props.cols" :key="col.name" :props="props">{{ col.value }}</q-td>
        </q-tr>
        <q-tr v-show="props.expand" :props="props">
            <q-td colspan="100%"><pre class="text-xs whitespace-pre-wrap">{{ props.row.data }}</pre></q-td>
        </q-tr>
    """,
    )
    page: dict[str, list[Any]] = {"rows": []}

    async def load(after: int, reset: bool = False) -> None:
        if reset:
            history.clear()
        batch = await run.io_bound(lambda: list(store.read(after=after, limit=EVENTS_PAGE)))
        state["after"] = after
        page["rows"] = batch
        table.rows = [
            {
                "position": e.position,
                "timestamp": e.occurred_at.isoformat(timespec="seconds"),
                "event_type": e.event_type,
                "aggregate": f"{e.stream_type} {e.stream_id} v{e.stream_version}",
                "actor": e.actor,
                "app": e.app,
                "data": json.dumps(e.data, indent=2, default=str),
            }
            for e in batch
        ]
        table.update()
        prev.set_enabled(bool(history))
        nxt.set_enabled(len(batch) == EVENTS_PAGE)

    async def forward() -> None:
        if page["rows"]:
            history.append(state["after"])
            await load(page["rows"][-1].position)

    async def back() -> None:
        if history:
            await load(history.pop())

    await load(0)


async def members() -> None:
    """Org members (D52): the built-in 'org' module's remote_ui page."""
    from tgzr.libs.nice.tools.remote_ui import RemoteRenderer

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_MEMBERS_ADMIN):
        ui.label(f"Forbidden: needs {PERM_MEMBERS_ADMIN}").classes("text-negative").mark("forbidden")
        return
    renderer = RemoteRenderer(client=_api(), headers=_bearer)
    try:
        await renderer.render_url("/pages/org/members", ui.column().classes("w-full").mark("members-page"))
    except Exception as e:  # HTTP error (with the API's detail), invalid document
        log.warning("admin UI: members page: %s", e)
        ui.label(f"Cannot load the members page: {e}").classes("text-negative").mark("members-error")


async def services() -> None:
    """Service principals (V3-D12, V3-D55): list, register (the org issues the credential), remove.
    Relations are granted to services on the Access page (``org:self#reactor@service:<client id>``)."""
    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_SERVICES_ADMIN):
        ui.label(f"Forbidden: needs {PERM_SERVICES_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ui.label("Services").classes("text-2xl")
    ui.label(
        "Services (reactors, integrations) call this org with a credential the org issues. Grant them "
        "relations on the Access page (for example org:self#reactor@service:<client id>)."
    ).classes("opacity-70")

    async def fresh_principal() -> Principal | None:
        q = await current_principal()  # re-validate before every action (fail closed)
        if q is None or not n.allows(q, PERM_SERVICES_ADMIN):
            ui.notify(f"Your session ended or lost {PERM_SERVICES_ADMIN}", type="negative")
            return None
        return q

    def rows() -> list[Any]:
        from tgzr.orgs.org.builtin.services import SERVICES_PROJECTION, org_services

        n.projections.get(SERVICES_PROJECTION).wait_for(n.store.max_position(), 2.0)
        with n.read_engine.connect() as conn:
            return list(conn.execute(select(org_services).order_by(org_services.c.name)).all())

    async def execute(q: Principal, command: str, payload: dict[str, Any], service_id: str | None) -> bool:
        try:
            await run.io_bound(n.commands.execute, q, "org.Service", command, payload, service_id)
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return False
        return True

    @ui.refreshable
    async def service_list() -> None:
        found = [r for r in (await run.io_bound(rows) or []) if r.state == "active"]  # None: the app is stopping
        if not found:
            ui.label("No services yet.").classes("opacity-70").mark("no-services")
            return
        with ui.column().classes("w-full gap-1").mark("services"):
            for r in found:
                with ui.row().classes("w-full items-center gap-4 border-b py-1").mark(f"service-{r.id}"):
                    ui.label(r.name).classes("font-medium min-w-40")
                    ui.label(f"service:{r.client_id}").classes("font-mono text-xs").mark(f"service-subject-{r.id}")

                    async def do_remove(r: Any = r) -> None:
                        q = await fresh_principal()
                        if q is None or not await execute(q, "remove", {}, r.id):
                            return
                        service_list.refresh()

                    ui.button("Remove", on_click=do_remove).props("flat dense color=negative").mark(f"remove-{r.id}")

    ui.label("New service").classes("text-lg mt-4")
    with ui.row().classes("items-end gap-2"):
        name = ui.input("Name").mark("service-name")
        create_btn = ui.button("Register").mark("service-create")
    error = ui.label("").classes("text-negative").mark("service-error")

    async def create() -> None:
        error.set_text("")
        q = await fresh_principal()
        if q is None:
            return
        # V3-D55: a credential issued by the org, shown once; nothing in the IdP.
        from tgzr.orgs.org.service_tokens import hash_secret, new_client_id, new_secret

        cid, secret = new_client_id(), new_secret()
        register = {"name": name.value or "", "client_id": cid}
        try:
            res = await run.io_bound(n.commands.execute, q, "org.Service", "register", register, None)
            payload = {"secret_hash": hash_secret(secret)}
            await run.io_bound(n.commands.execute, q, "org.Service", "issue_credential", payload, res.aggregate_id)
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return
        name.value = ""
        service_list.refresh()
        with ui.dialog().props("persistent") as dialog, ui.card().classes("gap-2"):
            ui.label("Service credential").classes("text-lg")
            ui.label("Copy the secret now: it will not be shown again.").classes("text-warning")
            ui.input("Client id", value=cid).props("readonly").classes("w-[36rem] font-mono").mark("new-client-id")
            ui.input("Client secret", value=secret).props("readonly").classes("w-[36rem] font-mono").mark("new-secret")
            ui.button("Close", on_click=dialog.close).props("flat")
        dialog.open()

    create_btn.on_click(create)
    ui.label("Services").classes("text-lg mt-4")
    await service_list()

    ui.label("Reactors").classes("text-lg mt-4")
    ui.label(
        "Reactors declared for this org ('tgzr.orgs.org reactors declare'), with their health from the "
        "heartbeat each one sends every 30 s."
    ).classes("opacity-70")

    @ui.refreshable
    async def reactor_list() -> None:
        from tgzr.orgs.contract import NoParams

        found = await run.io_bound(n.queries.run, p, "org", "reactors", NoParams(), n.store.max_position() or None)
        if not found:
            ui.label("No reactors declared.").classes("opacity-70").mark("no-reactors")
            return
        with ui.column().classes("w-full gap-1").mark("reactors"):
            for r in found:
                if r.seen_at is None:
                    health, color = "never seen", "text-warning"
                elif r.online:
                    behind = f", {r.behind} events behind" if r.behind else ""
                    health, color = f"online{behind}", "text-positive"
                else:
                    health, color = f"offline since {r.seen_at:%Y-%m-%d %H:%M} UTC", "text-negative"
                with ui.row().classes("w-full items-center gap-4 border-b py-1").mark(f"reactor-{r.name}"):
                    ui.label(r.name).classes("font-medium min-w-40")
                    ui.label(f"{r.package} {r.running_version or r.version or ''}").classes("font-mono text-xs")
                    ui.label(r.placement).classes("min-w-20")
                    ui.label(health).classes(color).mark(f"reactor-health-{r.name}")

    await reactor_list()
    ui.button("Refresh", icon="refresh", on_click=reactor_list.refresh).props("flat dense").mark("reactors-refresh")


# -- links between orgs (cross-org.md, V3-D38) -------------------------------------------------


async def secrets_page() -> None:
    """Secrets (V3-D62): create, set a new value (write-only), delete, and who may read each
    (grants of ``user`` on ``secret:<id>``)."""
    from tgzr.orgs.contract.builtins.secrets import secret_object
    from tgzr.orgs.org.builtin.secrets import SECRETS_PROJECTION, secrets_table

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_SECRETS_ADMIN):
        ui.label(f"Forbidden: needs {PERM_SECRETS_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ui.label("Secrets").classes("text-2xl")
    ui.label(
        "Values modules use (a storage's password, a service's key). A value is never shown again: "
        "members granted on a secret read it; a new value or a delete makes the old one unreadable."
    ).classes("opacity-70")
    error = ui.label("").classes("text-negative").mark("secret-error")

    async def execute(aggregate: str, command: str, payload: dict[str, Any], agg_id: str | None = None) -> bool:
        error.set_text("")
        q = await current_principal()  # re-validate before every action (fail closed)
        if q is None:
            ui.notify("Your session ended", type="negative")
            return False
        try:
            await run.io_bound(n.commands.execute, q, aggregate, command, payload, agg_id)
            await run.io_bound(
                n.projections.wait_for, [SECRETS_PROJECTION, "entities.tree"], n.store.max_position(), 5.0
            )
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return False
        return True

    def rows() -> tuple[list[Any], dict[str, list[str]]]:
        n.projections.get(SECRETS_PROJECTION).wait_for(n.store.max_position(), 2.0)
        with n.read_engine.connect() as conn:
            found = list(conn.execute(select(secrets_table).order_by(secrets_table.c.name)).all())
            holders = {
                r.id: [h.subject for h in n.access_index.who(conn, secret_object(r.id)) if h.relation == "user"]
                for r in found
            }
        return found, holders

    @ui.refreshable
    async def secret_list() -> None:
        loaded = await run.io_bound(rows)
        if loaded is None:  # the app is stopping
            return
        found, holders = loaded
        if not found:
            ui.label("No secrets yet.").classes("opacity-70").mark("no-secrets")
            return
        choices = await run.io_bound(_subject_choices, n)
        with ui.column().classes("w-full gap-2").mark("secrets"):
            for r in found:
                with ui.card().classes("w-full").mark(f"secret-{r.name}"):
                    with ui.row().classes("w-full items-center gap-4"):
                        ui.label(r.name).classes("font-medium font-mono min-w-48")
                        ui.label(r.description or "").classes("opacity-70 grow")
                        ui.label(f"changed {r.changed_at:%Y-%m-%d %H:%M}" if r.changed_at else "").classes("text-xs")
                    with ui.row().classes("items-end gap-2"):
                        value = ui.input("New value", password=True, password_toggle_button=True).classes("w-96")
                        value.mark(f"secret-value-{r.name}")

                        async def set_value(r: Any = r, value: Any = value) -> None:
                            if not value.value:
                                error.set_text("Type the new value first")
                                return
                            if await execute("secrets.Secret", "set_value", {"value": value.value}, r.id):
                                value.value = ""
                                ui.notify(f"{r.name}: new value set, the old one can no longer be read")
                                secret_list.refresh()

                        async def remove(r: Any = r) -> None:
                            if await execute("secrets.Secret", "delete", {}, r.id):
                                secret_list.refresh()

                        ui.button("Set value", on_click=set_value).props("flat dense").mark(f"secret-set-{r.name}")
                        ui.button("Delete", on_click=remove).props("flat dense color=negative").mark(
                            f"secret-delete-{r.name}"
                        )
                    ui.label("Who may read it").classes("text-sm mt-2")
                    obj = secret_object(r.id)
                    with ui.column().classes("gap-0"):
                        for subject in holders.get(r.id, []):
                            with ui.row().classes("items-center gap-2"):
                                ui.label(choices.get(subject, subject)).classes("text-sm")

                                async def revoke(subject: str = subject, obj: str = obj) -> None:
                                    payload = {"object": obj, "relation": "user", "subject": subject}
                                    if await execute("access.Tuple", "revoke", payload):
                                        secret_list.refresh()

                                ui.button(icon="close", on_click=revoke).props("flat dense round size=sm")
                        if not holders.get(r.id):
                            ui.label("Only org admins").classes("text-sm opacity-70")
                    with ui.row().classes("items-end gap-2"):
                        who = ui.select(choices, label="Grant to", with_input=True).classes("min-w-72")
                        who.mark(f"secret-grant-who-{r.name}")

                        async def grant(who: Any = who, obj: str = obj) -> None:
                            if not who.value:
                                return
                            payload = {"object": obj, "relation": "user", "subject": who.value}
                            if await execute("access.Tuple", "grant", payload):
                                secret_list.refresh()

                        ui.button("Grant", on_click=grant).props("flat dense").mark(f"secret-grant-{r.name}")

    await secret_list()

    ui.label("New secret").classes("text-lg mt-4")
    with ui.row().classes("items-end gap-2"):
        name = ui.input("Name", placeholder="partner-ftp-password").mark("secret-name")
        description = ui.input("What it is for").classes("w-72").mark("secret-description")
        value = ui.input("Value", password=True, password_toggle_button=True).classes("w-72").mark("secret-new-value")

        async def create() -> None:
            payload = {"name": name.value or "", "description": description.value or "", "value": value.value or ""}
            if await execute("secrets.Secret", "create", payload):
                name.value, description.value, value.value = "", "", ""
                secret_list.refresh()

        ui.button("Create", on_click=create).mark("secret-create")


def _parse_grants(text: str) -> list[dict[str, str]]:
    """``entity:<id>#viewer, org:self#reactor`` (commas or lines) -> link relation grants."""
    out = []
    for item in re.split(r"[,\n]+", text or ""):
        item = item.strip()
        if not item:
            continue
        obj, sep, relation = item.rpartition("#")
        if not sep or not obj or not relation:
            raise ValueError(f"{item!r}: write '<object>#<relation>', for example 'entity:8c0e#viewer'")
        out.append({"object": obj, "relation": relation})
    return out


def _names(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,\s]+", text or "") if t.strip()]


def _grants_text(grants: Any) -> str:
    rel = [f"{g.object}#{g.relation}" for g in grants.relations]
    con = [f"connection: {c.for_app}" for c in grants.connections]
    return ", ".join(rel + con) or "-"


async def blobs_page() -> None:
    """The blob store and the blob links, read-only (org.blob_store, org.blob_links)."""
    from tgzr.libs.nice.controls.blob_views import blobs_view

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_BLOBS_READ):
        ui.label(f"Forbidden: needs {PERM_BLOBS_READ}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ui.label("Blobs").classes("text-2xl")
    ui.label(
        "Files the org keeps for modules, and where each one is used. Objects no link refers to are not listed."
    ).classes("opacity-70")
    error = ui.label("").classes("text-negative").mark("blobs-error")

    async def run_query(name: str, params: dict[str, Any]) -> dict[str, Any] | None:
        error.set_text("")
        q = await current_principal()  # re-validate before every read (fail closed)
        if q is None or not org().allows(q, PERM_BLOBS_READ):
            ui.notify(f"Your session ended or lost {PERM_BLOBS_READ}", type="negative")
            return None
        try:
            answer = await run.io_bound(n.queries.run, q, "org", name, params)
        except (Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return None
        return None if answer is None else answer.model_dump(mode="json")

    await blobs_view(lambda: run_query("blob_store", {}), lambda params: run_query("blob_links", params))


async def links_page() -> None:
    """Links between orgs: this org acting as an org in another org, and other orgs here (V3-D38)."""
    from tgzr.orgs.contract.builtins.links import AcceptLink, RequestLink
    from tgzr.orgs.org.builtin.links import LinkError

    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_LINKS_ADMIN):
        ui.label(f"Forbidden: needs {PERM_LINKS_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ui.label("Links").classes("text-2xl")
    ui.label(
        "A link lets an org act as an org in another org, with the relations and service connections the "
        "target grants. People are never linked: invite them, or use open membership (Members page)."
    ).classes("opacity-70")
    if n.links.own_url:
        ui.label(f"Other orgs know this org by its address: {n.links.own_url}").mark("links-address")
    else:
        ui.label(
            "This org has no public address, by which other orgs would know it: set PUBLIC_URL in its settings, "
            "then restart it."
        ).classes("text-orange-9").mark("links-no-address")
    error = ui.label("").classes("text-negative").mark("links-error")

    async def fresh_principal() -> Principal | None:
        q = await current_principal()  # re-validate before every action (fail closed)
        if q is None or not org().allows(q, PERM_LINKS_ADMIN):
            ui.notify(f"Your session ended or lost {PERM_LINKS_ADMIN}", type="negative")
            return None
        return q

    async def act(fn: Any, *args: Any, done: str) -> None:
        """Run a link operation (it may call the peer org); report its outcome."""
        error.set_text("")
        q = await fresh_principal()
        if q is None:
            return
        try:
            await run.io_bound(fn, q, *args)
        except (LinkError, CommandRejected, Forbidden, ValidationError, ValueError) as e:
            error.set_text(str(e))
            return
        ui.notify(done, type="positive")
        link_list.refresh()
        policy_form.refresh()

    @ui.refreshable
    async def link_list() -> None:
        rows = await run.io_bound(n.queries.run, p, "links", "links", {}, n.store.max_position() or None)
        if not rows:
            ui.label("No links yet.").classes("opacity-70").mark("no-links")
            return
        with ui.column().classes("w-full gap-1").mark("links"):
            for r in rows:
                with ui.card().classes("w-full gap-1").mark(f"link-{r.id}"):
                    with ui.row().classes("w-full items-center gap-3"):
                        arrow = "to" if r.direction == "outgoing" else "from"
                        ui.label(f"{arrow} {r.peer_name or r.peer_url}").classes("font-medium")
                        ui.label(r.peer_url).classes("text-xs opacity-70")
                        color = {"established": "positive", "pending": "info", "refused": "warning"}.get(
                            r.state, "grey"
                        )
                        ui.chip(r.state, color=color).mark(f"link-state-{r.id}")
                    ui.label(f"Grants: {_grants_text(r.grants)}").classes("text-sm").mark(f"link-grants-{r.id}")
                    if r.connections:
                        ui.label(f"Connections asked: {', '.join(r.connections)}").classes("text-sm")
                    if r.message:
                        ui.label(f"Message: {r.message}").classes("text-sm opacity-70")
                    if r.reason:
                        ui.label(f"Reason: {r.reason}").classes("text-sm opacity-70")
                    if r.code:
                        with ui.row().classes("items-center gap-3"):
                            ui.label(r.code).classes("text-xl font-mono").mark(f"link-code-{r.id}")
                            ui.label(
                                f"Tell this code to an admin of {r.peer_name or r.peer_url}, by phone or in a chat "
                                "you trust. They need it to accept."
                            ).classes("text-sm opacity-70")
                    waiting = r.direction == "incoming" and r.state == "pending"
                    if waiting and r.by_code:
                        ui.label(
                            f"Nothing proves yet that {r.peer_url} sent this request: that org cannot be reached from "
                            "here. Call one of its admins yourself and type the code they read to you. If they did "
                            "not ask, refuse."
                        ).classes("text-sm text-orange-9").mark(f"link-unproven-{r.id}")
                    with ui.row().classes("items-end gap-2"):
                        if waiting:
                            code = (
                                ui.input("Their code").classes("w-40").mark(f"accept-code-{r.id}")
                                if r.by_code
                                else None
                            )
                            rel = (
                                ui.input("Relations to grant (object#relation, ...)")
                                .classes("w-96")
                                .mark(f"accept-relations-{r.id}")
                            )
                            con = (
                                ui.select(
                                    list(r.connections), value=list(r.connections), multiple=True, label="Connections"
                                )  # fmt: skip
                                .classes("min-w-48")
                                .mark(f"accept-connections-{r.id}")
                            )

                            def accept(
                                q: Principal, r: Any = r, rel: Any = rel, con: Any = con, code: Any = code
                            ) -> Any:
                                grants = AcceptLink(
                                    code=(code.value or "") if code is not None else "",
                                    relations=_parse_grants(rel.value),
                                    connections=[{"for_app": a} for a in con.value or []],
                                )
                                return n.links.accept(q, r.id, grants)

                            ui.button("Accept", on_click=lambda accept=accept: act(accept, done="Link accepted")).mark(
                                f"accept-{r.id}"
                            )
                            ui.button(
                                "Refuse",
                                on_click=lambda r=r: act(lambda q: n.links.refuse(q, r.id, ""), done="Request refused"),
                            ).props("flat color=negative").mark(f"refuse-{r.id}")
                        if r.state in ("pending", "established") and not waiting:
                            if not (r.direction == "incoming" and r.by_code):  # that one cannot be called
                                ui.button(
                                    "Ask the peer",
                                    on_click=lambda r=r: act(lambda q: n.links.refresh(r.id), done="Link refreshed"),
                                ).props("flat").tooltip("After a lost notification").mark(f"refresh-{r.id}")
                            ui.button(
                                "Revoke" if r.state == "established" else "Cancel",
                                on_click=lambda r=r: act(lambda q: n.links.revoke(q, r.id, ""), done="Link revoked"),
                            ).props("flat color=negative").mark(f"revoke-{r.id}")

    ui.label("Ask another org for a link").classes("text-lg mt-4")
    with ui.row().classes("items-end gap-2"):
        target = ui.input("Target org URL").classes("w-80").mark("link-target")
        message = ui.input("Message").classes("w-64").mark("link-message")
        connections = ui.input("Apps asking for service connections").classes("w-64").mark("link-connections")
        by_code = (
            ui.checkbox("That org cannot reach this one: confirm with a code")
            .tooltip("For an org behind a firewall. You get a code to tell their admin.")
            .mark("link-by-code")
        )

        def request(q: Principal) -> Any:
            body = RequestLink(target_url=target.value or "", message=message.value or "",
                               connections=_names(connections.value), by_code=bool(by_code.value))  # fmt: skip
            return n.links.request(q, body)

        async def do_request() -> None:
            await act(request, done="Link requested")
            if not error.text:
                target.value, message.value, connections.value, by_code.value = "", "", "", False

        ui.button("Request", on_click=do_request).mark("link-request")

    @ui.refreshable
    async def policy_form() -> None:
        pol = await run.io_bound(n.queries.run, p, "links", "policy", {}, n.store.max_position() or None)
        with ui.card().classes("w-full").mark("links-policy"):
            ui.label("Auto-accept policy").classes("text-lg")
            ui.label(
                "Requests from these orgs (URLs, or * for any org) are accepted at once with the default grants: a "
                "service org uses * so that any studio org can link with no manual action. A request to confirm "
                "with a code always waits for you."
            ).classes("opacity-70")
            auto = ui.input("Accept at once", value=", ".join(pol.auto_accept)).classes("w-full").mark("policy-auto")
            rel = (
                ui.input(
                    "Default relations (object#relation, ...)",
                    value=", ".join(f"{g.object}#{g.relation}" for g in pol.default_grants.relations),
                )
                .classes("w-full")
                .mark("policy-relations")
            )
            con = (
                ui.input(
                    "Default service connections (apps)",
                    value=", ".join(c.for_app for c in pol.default_grants.connections),
                )
                .classes("w-full")
                .mark("policy-connections")
            )

            def save(q: Principal) -> Any:
                payload = {
                    "auto_accept": _names(auto.value),
                    "default_grants": {
                        "relations": _parse_grants(rel.value),
                        "connections": [{"for_app": a} for a in _names(con.value)],
                    },
                }
                return n.commands.execute(q, "links.Policy", "set", payload, None)

            ui.button("Save the policy", on_click=lambda: act(save, done="Policy saved")).mark("policy-save")

    ui.label("Links").classes("text-lg mt-4")
    await link_list()
    await policy_form()


# -- publisher policy (V3-D26) --------------------------------------------------------------


async def publishers_page() -> None:
    """The publishers the desktops this org manages accept (cross-org.md "Publisher policy")."""
    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_PUBLISHERS_ADMIN):
        ui.label(f"Forbidden: needs {PERM_PUBLISHERS_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ui.label("Publishers").classes("text-2xl")
    ui.label(
        "The desktops this org manages build an environment only from these publishers' package indexes, "
        "including a partner org's environment. Linking never implies trusting a partner's publishers."
    ).classes("opacity-70")
    # Not the same setting: the org server's own modules (V3-D26 vs D9/D10), a common confusion.
    server = "; ".join(
        f"{pub}: {', '.join(n.settings.publisher_indexes(pub))}" for pub in n.settings.trusted_publishers
    )
    ui.label(
        "This is the desktops' policy, saved here. Which indexes this org server accepts its own modules from "
        f"is a separate server setting, TGZR_ORG_TRUSTED_PUBLISHERS (now {server or 'none'}): change it in the "
        "org's environment, not on this page."
    ).classes("text-sm opacity-70").mark("publishers-server-setting")
    error = ui.label("").classes("text-negative").mark("publishers-error")
    state: dict[str, Any] = {"rows": None}

    async def execute(command: str, payload: dict[str, Any]) -> bool:
        from tgzr.orgs.contract.builtins.org import PUBLISHER_POLICY_STREAM_ID

        error.set_text("")
        q = await current_principal()
        if q is None or not org().allows(q, PERM_PUBLISHERS_ADMIN):
            ui.notify(f"Your session ended or lost {PERM_PUBLISHERS_ADMIN}", type="negative")
            return False
        stream = None if command == "set" else PUBLISHER_POLICY_STREAM_ID  # set creates the one policy stream
        try:
            await run.io_bound(n.commands.execute, q, "org.PublisherPolicy", command, payload, stream)
        except (CommandRejected, Forbidden, ValidationError) as e:
            error.set_text(str(e))
            return False
        return True

    @ui.refreshable
    async def editor() -> None:
        pol = await run.io_bound(n.queries.run, p, "org", "publisher_policy", {}, n.store.max_position() or None)
        if state["rows"] is None:
            state["rows"] = [[name, url] for name, url in sorted(pol.accepted.items())]
        if pol.default:
            ui.label("Default: this org's own trusted publishers (no policy set).").classes("opacity-70").mark(
                "publishers-default"
            )
        with ui.column().classes("w-full gap-1").mark("publishers"):
            for i, row in enumerate(state["rows"]):
                with ui.row().classes("items-end gap-2").mark(f"publisher-{i}"):
                    ui.input("Publisher", value=row[0], on_change=lambda e, row=row: row.__setitem__(0, e.value)).mark(
                        f"publisher-name-{i}"
                    )
                    ui.input(
                        "Index URL", value=row[1], on_change=lambda e, row=row: row.__setitem__(1, e.value)
                    ).classes("w-96").mark(f"publisher-url-{i}")

                    def remove(i: int = i) -> None:
                        state["rows"].pop(i)
                        editor.refresh()

                    ui.button(icon="delete", on_click=remove).props("flat round color=negative").mark(
                        f"publisher-remove-{i}"
                    )

        def add() -> None:
            state["rows"].append(["", ""])
            editor.refresh()

        async def save() -> None:
            accepted = {name.strip(): url.strip() for name, url in state["rows"] if name.strip() or url.strip()}
            if await execute("set", {"accepted": accepted}):
                ui.notify("Publisher policy saved", type="positive")
                state["rows"] = None
                editor.refresh()

        async def reset() -> None:
            if await execute("reset", {}):
                ui.notify("Back to the org's own trusted publishers", type="positive")
                state["rows"] = None
                editor.refresh()

        with ui.row().classes("gap-2 mt-2"):
            ui.button("Add a publisher", icon="add", on_click=add).props("flat").mark("publisher-add")
            ui.button("Save", icon="save", on_click=save).mark("publishers-save")
            if not pol.default:
                ui.button("Reset to the default", on_click=reset).props("flat color=negative").mark("publishers-reset")

    await editor()


# -- modules (D47) ----------------------------------------------------------------


def _updates() -> UpdateChecker:
    checker = getattr(_APP.state, "module_updates", None) if _APP is not None else None
    if checker is None:  # pragma: no cover - create_app always sets it
        raise AdminUIError("the update checker is not available")
    return checker


def _distribution_version(dist: str | None) -> str:
    from importlib.metadata import PackageNotFoundError, version

    if not dist:
        return ""
    try:
        return version(dist)
    except PackageNotFoundError:
        return ""


def _result_card(r: OpResult) -> None:
    req = r.request
    target = ", ".join(split_requirements(req.get("requirement") or "")) or req.get("namespace") or ""
    what = f"{req.get('op')} {target}".strip()
    ok_cls = "bg-green-100 dark:bg-green-900" if r.ok else "bg-red-100 dark:bg-red-900"
    with ui.card().classes(f"w-full {ok_cls}").mark("last-result"):
        ui.label(f"Last change: {what}: {'done' if r.ok else 'failed'}").classes("font-medium").mark(
            "result-ok" if r.ok else "result-failed"
        )
        ui.label(
            f"requested by {req.get('actor', '?')} at {req.get('requested_at', '?')}, finished at {r.finished_at}"
        ).classes("text-xs opacity-70")
        if r.error:
            ui.code(r.error).classes("w-full text-xs").mark("result-error")
        if r.backup:
            ui.label(f"Database backup: {r.backup}").classes("text-xs")
        if r.log:
            with ui.expansion("Log").classes("w-full"):
                ui.code("\n".join(r.log)).classes("w-full text-xs")


EDGE_PLATFORMS = (
    "x86_64-pc-windows-msvc",
    "aarch64-pc-windows-msvc",
    "x86_64-unknown-linux-gnu",
    "aarch64-unknown-linux-gnu",
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
)


def _edge_result(r: EdgeRequirements, *, mark: str) -> None:
    """One edge_requirements answer (D48): its problems first, then the plugins."""
    bad = bool(r.conflicts or r.errors)
    cls = "bg-amber-100 dark:bg-amber-900" if bad else ""
    who = ", ".join([*(f"group:{g}" for g in r.groups), *r.relations]) or "no group or relation"
    with ui.card().classes(f"w-full {cls}").mark(mark):
        ui.label(f"{r.client} on {r.python_platform}, Python {r.python_version} ({who})").classes("font-medium")
        for c in r.conflicts:
            ui.label(f"Conflict between {', '.join(c.modules)} on {', '.join(c.packages)}").classes(
                "text-negative"
            ).mark("edge-conflict")
            ui.code(c.message).classes("w-full text-xs")
        for e in r.errors:
            ui.label(f"Module {e.module}: {e.message}").classes("text-negative").mark("edge-error")
        if not r.plugins:
            ui.label("No home plugins").classes("text-xs opacity-70")
        for pl in r.plugins:
            ui.label(
                f"{pl.name} {pl.version or '(unresolved)'}: {pl.requirement or 'any version'}, "
                f"from {', '.join(pl.declared_by)}"
            ).classes("text-sm").mark(f"edge-plugin-{pl.name}")


def _index_label(url: str) -> str:
    """An index's short name: ``https://pi.example/tgzr/beta/+simple`` gives ``tgzr/beta``."""
    parts = urllib.parse.urlsplit(url)
    path = [x for x in parts.path.strip("/").split("/") if x not in ("", "+simple", "simple")]
    return "/".join(path) or parts.netloc


async def modules() -> None:
    """Installed modules (D47): details, update check, install, upgrade,
    uninstall; the home plugins they declare (D48)."""
    p = await _guard()
    if p is None:
        return
    if not org().allows(p, PERM_MODULES_ADMIN):
        ui.label(f"Forbidden: needs {PERM_MODULES_ADMIN}").classes("text-negative").mark("forbidden")
        return
    n = org()
    ops = ModuleOps(n.settings.project_dir)
    supervised = supervisor_pid() is not None
    updates: dict[str, UpdateInfo] = {}

    ui.label("Modules").classes("text-2xl")
    ui.label(
        "Installing, upgrading or uninstalling a module restarts the org: it is stopped, the database is "
        "backed up, the change is resolved, checked and migrated (or rolled back), then the org starts again. "
        "This page reconnects when the org is back."
    ).classes("opacity-70")

    async def fresh_principal() -> Principal | None:
        q = await current_principal()
        if q is None or not org().allows(q, PERM_MODULES_ADMIN):
            ui.notify(f"Your session ended or lost {PERM_MODULES_ADMIN}", type="negative")
            return None
        return q

    async def request(payload: dict[str, Any]) -> bool:
        q = await fresh_principal()
        if q is None:
            return False
        try:
            await run.io_bound(n.commands.execute, q, ModuleChange.TOPIC, "request", payload)
        except (CommandRejected, Forbidden) as e:
            ui.notify(str(e), type="negative", multi_line=True)
            return False
        ui.notify("Change requested: the org restarts to apply it", type="positive")
        status.refresh()
        return True

    def confirm(text: str, label: str, payload: dict[str, Any], color: str = "primary") -> None:
        with ui.dialog() as dialog, ui.card():
            ui.label(text)
            ui.label("The org is unavailable while the change is applied.").classes("text-xs opacity-70")
            with ui.row():
                ui.button("Cancel", on_click=dialog.close).props("flat")

                async def go() -> None:
                    dialog.close()
                    await request(payload)

                ui.button(label, on_click=go).props(f"color={color}").mark("confirm-change")
        dialog.open()

    @ui.refreshable
    def status() -> None:
        if not supervised:
            with ui.card().classes("w-full bg-amber-100 dark:bg-amber-900").mark("unsupervised"):
                ui.markdown(
                    "This org runs **without its supervisor** (`tgzr.orgs.org run --no-supervisor`), so it cannot "
                    "change its own modules. Use `tgzr.orgs.org modules install/uninstall` on the server."
                )
        pending = ops.pending()
        if pending is not None:
            with ui.card().classes("w-full").mark("pending"):
                with ui.row().classes("items-center gap-2"):
                    ui.spinner()
                    ui.label(f"Applying: {pending.describe()} (requested by {pending.actor})")
        history = ops.history(1)
        if history:
            _result_card(history[0])

    def locked_from(lm: Any) -> tuple[str | None, str | None]:
        """The index ``lm`` is locked from and, when it is not its publisher's main one, that one."""
        from tgzr.orgs.org.installer import needs_pin

        if not lm.source.startswith("registry:"):
            return None, None
        registry = lm.source.removeprefix("registry:")
        indexes = n.settings.publisher_indexes(lm.module.publisher)
        return registry, (indexes[0] if needs_pin(registry, indexes) else None)

    @ui.refreshable
    def module_list() -> None:
        busy = ops.pending() is not None
        can_change = supervised and not busy
        to_pin = [ns for ns, lm in n.registry.modules.items() if locked_from(lm)[1]]
        if to_pin:
            with ui.card().classes("w-full").mark("modules-to-pin"):
                ui.label(
                    f"{len(to_pin)} module(s) locked from another index than their publisher's main one "
                    f"({', '.join(to_pin)}). The org loads them only while trusted_publishers lists that index too. "
                    "Pin re-locks them from their publisher's main index (kept in the org's pyproject.toml)."
                ).classes("text-sm")
                ui.button(
                    "Pin to the main indexes",
                    icon="push_pin",
                    on_click=lambda: confirm(
                        f"Pin {', '.join(to_pin)} to their publishers' main indexes? "
                        "If one cannot be resolved there, nothing changes.",
                        "Pin",
                        {"op": "pin"},
                    ),
                ).props("" if can_change else "disable").mark("pin-modules")
        with ui.column().classes("w-full gap-0").mark("modules-list"):
            for ns, lm in n.registry.modules.items():
                m = lm.module
                d = m.describe()
                u = updates.get(ns)
                builtin = lm.source in ("core", "builtin") or lm.distribution is None
                with ui.row().classes("w-full items-center gap-4 border-b py-1 no-wrap").mark(f"module-{ns}"):
                    with ui.expansion(ns).classes("grow").props("dense"):
                        _module_details(lm, d)
                    ui.label(_distribution_version(lm.distribution) or m.version).classes("min-w-20")
                    ui.label(m.publisher).classes("min-w-28")
                    registry, main = locked_from(lm)
                    if registry is None:
                        ui.label("built in" if builtin else "local").classes("min-w-20 text-xs opacity-70").tooltip(
                            lm.source
                        )
                    elif main is None:
                        ui.label(_index_label(registry)).classes("min-w-20 text-xs opacity-70").tooltip(
                            f"Locked from {registry}"
                        ).mark(f"index-{ns}")
                    else:
                        with ui.row().classes("min-w-20 items-center gap-1 no-wrap text-warning").mark(f"index-{ns}"):
                            ui.icon("warning", size="xs")
                            ui.label(_index_label(registry)).classes("text-xs")
                            ui.tooltip(f"Locked from {registry}, not from its publisher's main index {main}: Pin")
                    if u is None:
                        ui.label("").classes("min-w-36")
                    elif u.available:
                        ui.button(
                            f"Update to {u.latest}",
                            icon="upgrade",
                            on_click=lambda ns=ns, u=u: confirm(
                                f"Upgrade {ns} from {u.installed} to {u.latest}?",
                                "Upgrade",
                                {"op": "upgrade", "namespace": ns, "version": u.latest},
                            ),
                        ).props("dense" + ("" if can_change else " disable")).mark(f"upgrade-{ns}")
                    else:
                        ui.label(u.error or "up to date").classes("min-w-36 text-xs opacity-70").mark(f"update-{ns}")
                    if builtin:
                        continue
                    dependents = sorted(o for o, x in n.registry.modules.items() if ns in x.module.requires)
                    btn = (
                        ui.button(
                            icon="delete",
                            color="negative",
                            on_click=lambda ns=ns: confirm(
                                f"Uninstall {ns}? Its projections are dropped; its events stay in the log.",
                                "Uninstall",
                                {"op": "uninstall", "namespace": ns},
                                "negative",
                            ),
                        )
                        .props("flat round" + ("" if can_change and not dependents else " disable"))
                        .mark(f"uninstall-{ns}")
                    )
                    btn.tooltip(f"Required by {', '.join(dependents)}" if dependents else "Uninstall")

    async def check_updates(refresh: bool) -> None:
        check_btn.props("loading")
        try:
            found = await run.io_bound(lambda: _updates().check(n.registry, refresh=refresh))
        except Exception as e:  # network etc.: the page still works
            ui.notify(f"Update check failed: {e}", type="warning")
            return
        finally:
            check_btn.props(remove="loading")
        updates.clear()
        updates.update({u.namespace: u for u in found})
        module_list.refresh()

    status()
    with ui.row().classes("w-full items-center mt-4"):
        ui.label("Installed").classes("text-lg grow")
        check_btn = (
            ui.button("Check for updates", icon="refresh", on_click=lambda: check_updates(True))
            .props("flat")
            .mark("check-updates")
        )
    module_list()

    @ui.refreshable
    def edge_recent() -> None:
        recent = n.edge_requirements.recent()
        problems = [r for r in recent if r.conflicts or r.errors]
        if not recent:
            ui.label("No desktop asked since the org started.").classes("text-xs opacity-70").mark("edge-none")
        elif not problems:
            ui.label(f"No conflict or module error in the {len(recent)} recent desktop request(s).").classes(
                "text-xs opacity-70"
            ).mark("edge-ok")
        for r in problems:
            _edge_result(r, mark="edge-warning")

    with ui.card().classes("w-full mt-4").mark("edge-requirements"):
        with ui.row().classes("w-full items-center"):
            ui.label("Home plugins").classes("text-lg grow")
            ui.button(icon="refresh", on_click=lambda: edge_recent.refresh()).props("flat round dense").tooltip(
                "Reload recent requests"
            )
        ui.label(
            "Desktops install the plugins the modules declare (edge_requirements), resolved for their platform "
            "against the trusted indexes. Problems seen in recent desktop requests are listed here."
        ).classes("text-xs opacity-70")
        edge_recent()
        with ui.row().classes("w-full items-end gap-4"):
            edge_client = (
                ui.input(
                    "Edge", value=f"tgzr.edge.nice_client=={_distribution_version('tgzr.edge.nice_client') or '0.1.0'}"
                )
                .classes("min-w-56")
                .mark("edge-client")
            )
            edge_python = ui.input("Python", value="3.12").classes("w-20").mark("edge-python")
            edge_platform = (
                ui.select(list(EDGE_PLATFORMS), value=EDGE_PLATFORMS[0], label="Platform", new_value_mode="add-unique")
                .classes("min-w-64")
                .mark("edge-platform")
            )
            edge_groups = (
                ui.input("Groups", placeholder="comma-separated, e.g. td, staff").classes("grow").mark("edge-groups")
            )
            edge_relations = (
                ui.input("Org relations", placeholder="e.g. member, storage:manager")
                .classes("grow")
                .mark("edge-relations")
            )
            edge_btn = ui.button("Check", icon="rule").mark("edge-check")
        edge_out = ui.column().classes("w-full")

        async def check_edge() -> None:
            try:
                query = EdgeQuery(
                    client=edge_client.value or "",
                    python_version=edge_python.value or "",
                    python_platform=edge_platform.value or "",
                )
            except ValidationError as e:
                ui.notify("; ".join(err["msg"] for err in e.errors()), type="warning", multi_line=True)
                return
            groups = frozenset(g for g in re.split(r"[\s,]+", edge_groups.value or "") if g)
            relations = frozenset(r for r in re.split(r"[\s,]+", edge_relations.value or "") if r)
            edge_btn.props("loading")
            try:
                result = await run.io_bound(n.edge_requirements.get, query.edge_info(groups, relations), refresh=True)
            finally:
                edge_btn.props(remove="loading")
            edge_out.clear()
            with edge_out:
                _edge_result(result, mark="edge-check-result")
            edge_recent.refresh()

        edge_btn.on_click(check_edge)

    with ui.card().classes("w-full mt-4").mark("install"):
        ui.label("Install modules").classes("text-lg")
        with ui.row().classes("w-full items-end gap-4 no-wrap"):
            req = (
                ui.input(
                    "Requirements",
                    placeholder="one or several, e.g. tgzr.orgs.modules.tasks tgzr.orgs.modules.talky>=1.2",
                )
                .classes("grow")
                .mark("install-requirement")
            )
            indexes = {"": "default (the org project's indexes)"} | {
                url: f"{pub}: {url}"
                for pub in n.settings.trusted_publishers
                for url in n.settings.publisher_indexes(pub)
            }
            index = ui.select(indexes, value="", label="Index").classes("min-w-64").mark("install-index")

            async def install() -> None:
                text = (req.value or "").strip()
                if not text:
                    ui.notify("Enter a requirement", type="warning")
                    return
                if await request({"op": "install", "requirement": text, "index": index.value or None}):
                    req.value = ""
                    module_list.refresh()

            ui.button("Install", icon="download", on_click=install).props("" if supervised else "disable").mark(
                "install-button"
            )
        ui.label(
            "Separate several modules with spaces or commas: they are installed together, with one backup and "
            "one restart. If one cannot be installed, none is."
        ).classes("text-xs opacity-70")
        if n.settings.allow_local_modules:
            ui.label("allow_local_modules is on: a local path is accepted (installed editable).").classes(
                "text-xs opacity-70"
            )

    seen = {"pending": ops.pending() is not None}

    def poll() -> None:
        # While a change is pending (before the org stops), follow it.
        now = ops.pending() is not None
        if now != seen["pending"]:
            seen["pending"] = now
            status.refresh()
            module_list.refresh()

    ui.timer(2.0, poll)
    ui.timer(0.1, lambda: check_updates(False), once=True)


def _module_details(lm: Any, d: dict[str, Any]) -> None:
    with ui.column().classes("gap-1 text-sm").mark(f"details-{d['namespace']}"):
        if d.get("description"):
            ui.label(d["description"])
        ui.label(f"Module {d['version']}, org API {d['org_api']}, distribution {lm.distribution or '-'}").classes(
            "text-xs opacity-70"
        )
        ui.label(f"Source: {lm.source}").classes("text-xs opacity-70")
        if d["requires"]:
            ui.label(f"Requires: {', '.join(d['requires'])}")
        if d.get("edge_requirements"):
            ui.label("Declares home plugins (edge_requirements)")
        for a in d["aggregates"]:
            ui.label(f"Aggregate {a['type']} (read: {a['read_permission']}): {', '.join(a['event_types'])}")
        for c in d["commands"]:
            ui.label(f"Command {c['aggregate_type']}/{c['name']} ({c['permission']})").tooltip(c["description"] or "")
        for q in d["queries"]:
            ui.label(f"Query {q['name']} ({q['permission']})").tooltip(q["description"] or "")
        for pg in d["pages"]:
            ui.label(f"Page {pg['name']} ({pg['permission']})").tooltip(pg["description"] or "")
        for r in d["reactions"]:
            ui.label(f"Reaction {r['name']}: {', '.join(r['event_types'])}")
        if d["background_tasks"]:
            ui.label(f"Background tasks: {', '.join(d['background_tasks'])}")
        if d["projections"]:
            ui.label(f"Projections: {', '.join(d['projections'])}")
