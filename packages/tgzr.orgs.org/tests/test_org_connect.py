"""tgzr.orgs.connect sign-in against a live org (the generated SDK is gone, V3-D10; the SSE
stream is tested in test_stream.py, services in test_services.py).

Milestone 7: the generated Python client SDK and the desktop helpers,
end to end against a live org (uvicorn) with the first-party modules."""

from __future__ import annotations

import base64
import hashlib
import time

import httpx
import pytest
from org_conftest import FakeProvider, RoutingTransport
from tgzr.orgs.connect import LoginError, MemoryTokenStore, OrgConnection, Tokens, pkce_pair


@pytest.fixture
def provider(issuer):
    return FakeProvider(issuer)


def connection(live_org, provider, store=None):
    return OrgConnection(
        live_org,
        token_store=store or MemoryTokenStore(),
        http=httpx.Client(transport=RoutingTransport(provider), timeout=10),
    )


def test_pkce_pair_is_rfc7636_s256():
    v, c = pkce_pair()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def test_login_rejects_state_mismatch(live_org, provider):
    provider.tamper_state = True
    conn = connection(live_org, provider)
    with pytest.raises(LoginError, match="state mismatch"):
        conn.login(open_browser=provider.browser, timeout=10)
    assert conn.store.load(conn.org_url) is None


def test_expired_access_token_is_refreshed(live_org, provider):
    store = MemoryTokenStore()
    conn = connection(live_org, provider, store)
    t = conn.login(open_browser=provider.browser, timeout=10)
    store.save(conn.org_url, Tokens(access_token="stale", expires_at=time.time() - 1, refresh_token=t.refresh_token))
    fresh = conn.access_token()
    assert fresh != "stale"
    r = httpx.get(f"{conn.org_url}/queries/directory/people", headers={"Authorization": f"Bearer {fresh}"})
    assert [p["name"] for p in r.json()] == ["alice"]


def test_one_store_holds_several_orgs(live_org, provider):
    store = MemoryTokenStore()
    a = connection(live_org, provider, store)
    a.login(open_browser=provider.browser, timeout=10)
    other = "https://other-organization.example"
    store.save(other, Tokens(access_token="x", expires_at=time.time() + 60))
    assert set(store.data) == {a.org_url, other}


def test_scopes_come_from_the_org(live_org, provider, org):
    """The desktop client requests exactly the scopes the org publishes in
    /info, fixed since D52; there are no per-app scopes (D37)."""
    conn = connection(live_org, provider)
    assert conn.info()["auth"]["scopes"] == ["openid", "offline_access", "email", "profile"]
    tokens = conn.login(open_browser=provider.browser, timeout=10)
    assert tokens.scope == "openid offline_access email profile"
