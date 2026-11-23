"""Several live orgs in one test (cross-org.md, M7 acceptance).

Each org has its own SQLite database, its own audience and its own org identity
(client ``org-<name>``), all on the same test issuer (the single OIDC). Each
runs on a free port with uvicorn in a thread, so links make real HTTP calls.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from org_conftest import ISSUER, FakeIssuer, add_member, bearer, free_port, make_org_settings
from tgzr.orgs.org.api.app import create_app
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.db import StoreConfig
from tgzr.orgs.org.org import Org

SYSTEM = system_principal("test")


@dataclass
class LiveOrg:
    name: str
    org: Org
    url: str
    issuer: FakeIssuer
    server: Any = None
    thread: Any = None
    http: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=20))

    @property
    def audience(self) -> str:
        return self.org.settings.oidc_audience

    @property
    def client_id(self) -> str:
        return f"org-{self.name}"

    @property
    def admin(self) -> str:
        return f"{self.name}-admin"

    def token(self, sub: str, **kw: Any) -> str:
        """A person's token for this org (same issuer, this org's audience)."""
        return self.issuer.token(sub=sub, aud=self.audience, **kw)

    def headers(self, sub: str | None = None) -> dict[str, str]:
        return bearer(self.token(sub or self.admin))

    def post(self, path: str, json: Any = None, sub: str | None = None, **kw: Any) -> httpx.Response:
        return self.http.post(self.url + path, json=json, headers={**self.headers(sub), **kw.pop("headers", {})}, **kw)

    def get(self, path: str, sub: str | None = None, **kw: Any) -> httpx.Response:
        return self.http.get(self.url + path, headers=self.headers(sub), **kw)

    def command(
        self, name: str, payload: dict | None = None, aggregate_id: str | None = None, sub: str | None = None, **kw
    ):
        body: dict[str, Any] = {"command": name, "payload": payload or {}}
        if aggregate_id is not None:
            body["aggregate_id"] = aggregate_id
        return self.post("/commands", body, sub=sub, **kw)

    def query(self, name: str, params: dict | None = None, sub: str | None = None) -> httpx.Response:
        return self.post("/queries", {"query": name, "params": params or {}}, sub=sub)

    def run(self, aggregate: str, command: str, payload: dict, aggregate_id: str | None = None) -> Any:
        """A command as the system (test setup)."""
        return self.org.commands.execute(SYSTEM, aggregate, command, payload, aggregate_id)

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            self.thread.join(timeout=10)
        self.org.close()


def start_org(
    tmp_path: Path,
    issuer: FakeIssuer,
    name: str,
    modules: Iterable[Any] = (),
    *,
    oidc_issuer: str = ISSUER,
    **settings: Any,
) -> LiveOrg:
    """A migrated org named ``name`` with admin ``<name>-admin``, served on a free port."""
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    home = tmp_path / name
    home.mkdir(parents=True, exist_ok=True)
    config = StoreConfig(backend="sqlite", sqlite_path=str(home / "org.sqlite"))
    s = make_org_settings(
        config,
        home,
        name=name,
        oidc_issuer=oidc_issuer,
        oidc_audience=f"aud-{name}",
        org_client_id=f"org-{name}",
        public_url=url,
        **settings,
    )
    org = Org(s, modules=list(modules), jwks_fetch=issuer.jwks)
    org.migrate()
    add_member(org, f"{name}-admin", "admin", iss=oidc_issuer)
    org.catch_up()
    live = LiveOrg(name, org, url, issuer)

    def org_token(audience: str) -> str:
        return issuer.token(
            sub=live.client_id,
            aud=audience,
            azp=live.client_id,
            iss=oidc_issuer,
            extra={"email": None, "email_verified": None},
        )

    org.links.token = org_token
    server = uvicorn.Server(uvicorn.Config(create_app(org), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, f"org {name} did not start"
    live.server, live.thread = server, thread
    return live


def wait_until(predicate: Callable[[], Any], timeout: float = 10.0, what: str = "condition") -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def user_subject(sub: str, iss: str = ISSUER) -> str:
    return f"user:{iss}|{sub}"


def put_in_group(live: LiveOrg, group: str, sub: str) -> None:
    """``group:<group>#member@user:<iss>|<sub>`` in ``live``'s org."""
    live.run("access.Tuple", "grant", {"object": f"group:{group}", "relation": "member", "subject": user_subject(sub)})


def remove_from_group(live: LiveOrg, group: str, sub: str) -> None:
    live.run("access.Tuple", "revoke", {"object": f"group:{group}", "relation": "member", "subject": user_subject(sub)})


def link(
    requester: LiveOrg,
    target: LiveOrg,
    *,
    shared_groups: Iterable[str] = (),
    connections: Iterable[str] = (),
    accept: dict | None = None,
) -> str:
    """``requester`` asks ``target`` for a link (its admin approving ``shared_groups``);
    ``target``'s admin accepts with ``accept`` (unless its policy already did). The link id."""
    r = requester.post(
        "/links",
        {"target_url": target.url, "shared_groups": list(shared_groups), "connections": list(connections)},
    )
    assert r.status_code == 200, r.text
    link_id = r.json()["id"]
    if accept is not None:
        r = target.post(f"/links/{link_id}/accept", accept)
        assert r.status_code == 200, r.text
    wait_until(
        lambda: (
            (requester.org.link_book.get(link_id) or None)
            and requester.org.link_book.get(link_id).state == "established"
        ),
        what="the link to be established on the requesting side",
    )
    return link_id


def derived_roles(live: LiveOrg, sub: str) -> frozenset[str]:
    live.org.link_book._checked_at = 0.0
    live.org.link_book.refresh()
    return live.org.link_book.roles_of(ISSUER, sub)


def settle(*lives: LiveOrg) -> None:
    """Wait until every follower of these orgs reached the head of its log."""
    for live in lives:
        wait_until(
            lambda live=live: all(st["lag"] == 0 for st in live.org.followers.status().values()),
            what=f"{live.name}'s followers",
        )
