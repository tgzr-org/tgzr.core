"""Token refresh: one at a time per org, the waiting threads reuse its tokens."""

from __future__ import annotations

import threading
import time
import urllib.parse

import httpx
from tgzr.orgs.connect import MemoryTokenStore, OrgConnection, Tokens

ORG = "https://org.test"
ISSUER = "https://issuer.test"


class FakeServers:
    def __init__(self) -> None:
        self.refreshes: list[str] = []
        self._n = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{ORG}/info":
            return httpx.Response(200, json={"auth": {"issuer": ISSUER, "client_id": "desktop", "audience": "a"}})
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "token_endpoint": f"{ISSUER}/token",
                    "authorization_endpoint": f"{ISSUER}/authorize",
                },
            )
        if url == f"{ISSUER}/token":
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            self.refreshes.append(form["refresh_token"])
            time.sleep(0.2)  # long enough for the other threads to arrive meanwhile
            self._n += 1
            return httpx.Response(
                200,
                json={"access_token": f"access-{self._n}", "expires_in": 300, "refresh_token": f"refresh-{self._n}"},
            )
        return httpx.Response(404)


def test_concurrent_refreshes_make_one_request():
    servers = FakeServers()
    store = MemoryTokenStore()
    store.save(ORG, Tokens(access_token="old", expires_at=time.time() - 10, refresh_token="refresh-0"))
    results: list[str] = []

    def use() -> None:
        # one connection per thread, as a client's session and its update check do
        conn = OrgConnection(ORG, token_store=store, http=httpx.Client(transport=httpx.MockTransport(servers.handle)))
        results.append(conn.access_token())

    threads = [threading.Thread(target=use) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert servers.refreshes == ["refresh-0"]
    assert results == ["access-1"] * 4
    assert store.load(ORG).refresh_token == "refresh-1"


def test_a_valid_token_needs_no_refresh():
    servers = FakeServers()
    store = MemoryTokenStore()
    store.save(ORG, Tokens(access_token="fresh", expires_at=time.time() + 300, refresh_token="r"))
    conn = OrgConnection(ORG, token_store=store, http=httpx.Client(transport=httpx.MockTransport(servers.handle)))
    assert conn.access_token() == "fresh" and servers.refreshes == []
