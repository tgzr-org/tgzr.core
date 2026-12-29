"""Token sources: client credentials (discovery, caching, refresh), static tokens, invalidation."""

from __future__ import annotations

import base64
import threading
import time
import urllib.parse

import httpx
import pytest
from cn_fakes import ISSUER, ORG, Recorder
from tgzr.orgs.connect import (
    ClientCredentials,
    LoginError,
    MemoryTokenStore,
    OrgConnection,
    StaticToken,
    Tokens,
    TokenSource,
)
from tgzr.orgs.connect import tokens as tokens_module


class IdP:
    """An OIDC provider issuing access-1, access-2... with ``expires_in``."""

    def __init__(self, expires_in: int = 300, methods: list[str] | None = None, delay: float = 0) -> None:
        self.expires_in = expires_in
        self.methods = methods
        self.delay = delay
        self.issued = 0
        self.rec = Recorder(self.respond)

    def respond(self, req: httpx.Request, i: int) -> httpx.Response:
        url = str(req.url)
        if url == f"{ORG}/info":
            return httpx.Response(200, json={"auth": {"issuer": ISSUER, "audience": "https://org.test/api"}})
        if url == f"{ISSUER}/.well-known/openid-configuration":
            meta = {"issuer": ISSUER, "token_endpoint": f"{ISSUER}/oauth/token"}
            if self.methods is not None:
                meta["token_endpoint_auth_methods_supported"] = self.methods
            return httpx.Response(200, json=meta)
        if url == f"{ISSUER}/oauth/token":
            time.sleep(self.delay)
            self.issued += 1
            return httpx.Response(200, json={"access_token": f"access-{self.issued}", "expires_in": self.expires_in})
        return httpx.Response(404)

    def token_requests(self) -> list[httpx.Request]:
        return [r for r in self.rec.requests if r.url.path == "/oauth/token"]

    def form(self, index: int = -1) -> dict[str, str]:
        return dict(urllib.parse.parse_qsl(self.token_requests()[index].content.decode()))


def test_discovers_the_token_endpoint_and_authenticates_with_basic():
    idp = IdP()
    cc = ClientCredentials("svc id", "s3cr:t", issuer=ISSUER, audience="https://org.test/api", http=idp.rec.client())
    assert cc.access_token() == "access-1"
    assert idp.form() == {"grant_type": "client_credentials", "audience": "https://org.test/api"}
    auth = idp.token_requests()[0].headers["Authorization"]
    # RFC 6749 2.3.1: id and secret are form-urlencoded before base64
    assert base64.b64decode(auth.removeprefix("Basic ")).decode() == "svc%20id:s3cr%3At"


def test_uses_client_secret_post_when_it_is_all_the_idp_supports():
    idp = IdP(methods=["client_secret_post", "private_key_jwt"])
    cc = ClientCredentials("svc", "secret", issuer=ISSUER, http=idp.rec.client())
    cc.access_token()
    assert idp.form() == {"grant_type": "client_credentials", "client_id": "svc", "client_secret": "secret"}
    assert "Authorization" not in idp.token_requests()[0].headers


def test_a_token_url_needs_no_discovery():
    idp = IdP()
    cc = ClientCredentials("svc", "secret", token_url=f"{ISSUER}/oauth/token", scope="tgzr", http=idp.rec.client())
    assert cc.access_token() == "access-1"
    assert [r.url.path for r in idp.rec.requests] == ["/oauth/token"]
    assert idp.form()["scope"] == "tgzr"


def test_for_org_needs_an_org_issued_client_id():
    with pytest.raises(ValueError, match="tgzr-svc-"):
        ClientCredentials.for_org(ORG, "svc", "secret")
    cc = ClientCredentials.for_org(ORG, "tgzr-svc-1", "secret")
    assert cc._token_url == f"{ORG}/services/token"


def test_the_token_is_cached_until_shortly_before_expiry(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(tokens_module.time, "time", lambda: now[0])
    idp = IdP(expires_in=300)
    cc = ClientCredentials("svc", "secret", issuer=ISSUER, refresh_margin=60, http=idp.rec.client())
    assert cc.access_token() == "access-1"
    now[0] += 239
    assert cc.access_token() == "access-1"
    now[0] += 1  # 60 s before expiry
    assert cc.access_token() == "access-2"
    assert idp.issued == 2
    assert len([r for r in idp.rec.requests if "well-known" in r.url.path]) == 1  # discovery cached


def test_a_short_token_is_refreshed_at_half_its_life(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(tokens_module.time, "time", lambda: now[0])
    idp = IdP(expires_in=20)
    cc = ClientCredentials("svc", "secret", issuer=ISSUER, http=idp.rec.client())
    cc.access_token()
    now[0] = 9.9
    assert cc.access_token() == "access-1"
    now[0] = 10.0
    assert cc.access_token() == "access-2"


def test_invalidate_fetches_a_new_token():
    idp = IdP()
    cc = ClientCredentials("svc", "secret", issuer=ISSUER, http=idp.rec.client())
    assert cc.access_token() == "access-1"
    cc.invalidate()
    assert cc.access_token() == "access-2"


def test_concurrent_callers_make_one_token_request():
    idp = IdP(delay=0.1)
    cc = ClientCredentials("svc", "secret", token_url=f"{ISSUER}/oauth/token", http=idp.rec.client())
    results: list[str] = []
    threads = [threading.Thread(target=lambda: results.append(cc.access_token())) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert results == ["access-1"] * 5 and idp.issued == 1


def test_a_refused_client_gets_a_clear_error_without_the_secret():
    rec = Recorder(
        lambda req, i: httpx.Response(401, json={"error": "invalid_client", "error_description": "bad secret"})
    )
    cc = ClientCredentials("svc", "very-secret", token_url=f"{ISSUER}/oauth/token", http=rec.client())
    with pytest.raises(LoginError) as err:
        cc.access_token()
    assert "invalid_client: bad secret" in str(err.value) and "'svc'" in str(err.value)
    assert "very-secret" not in str(err.value) and "very-secret" not in repr(cc)


def test_an_endpoint_that_fails_does_not_blame_the_id_or_secret():
    rec = Recorder(lambda req, i: httpx.Response(500, text="Internal Server Error"))
    cc = ClientCredentials("svc", "very-secret", token_url=f"{ISSUER}/oauth/token", http=rec.client())
    with pytest.raises(LoginError) as err:
        cc.access_token()
    assert "failed (500 Internal Server Error)" in str(err.value) and "not the id or secret" in str(err.value)
    assert "check the client id" not in str(err.value) and "very-secret" not in str(err.value)


def test_client_credentials_need_an_endpoint():
    with pytest.raises(ValueError, match="for_org"):
        ClientCredentials("svc", "secret")


def test_static_token():
    st = StaticToken("abc")
    st.invalidate()
    assert st.access_token() == "abc" and "abc" not in repr(st)
    with pytest.raises(ValueError):
        StaticToken("")


def test_every_source_is_a_token_source():
    conn = OrgConnection(ORG, token_store=MemoryTokenStore(), http=httpx.Client())
    cc = ClientCredentials("svc", "secret", token_url="https://x/token")
    for source in (conn, cc, StaticToken("t")):
        assert isinstance(source, TokenSource)


def test_org_connection_invalidate_forces_a_refresh():
    def respond(req: httpx.Request, i: int) -> httpx.Response:
        url = str(req.url)
        if url == f"{ORG}/info":
            return httpx.Response(200, json={"auth": {"issuer": ISSUER, "client_id": "desktop", "audience": "a"}})
        if url.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": ISSUER, "token_endpoint": f"{ISSUER}/token"})
        return httpx.Response(200, json={"access_token": "refreshed", "expires_in": 300, "refresh_token": "r2"})

    store = MemoryTokenStore()
    store.save(ORG, Tokens(access_token="current", expires_at=time.time() + 300, refresh_token="r1"))
    conn = OrgConnection(ORG, token_store=store, http=Recorder(respond).client())
    assert conn.access_token() == "current"
    conn.invalidate()
    assert conn.access_token() == "refreshed"
    assert store.load(ORG).refresh_token == "r2"


def test_org_connection_invalidate_keeps_a_newer_token():
    store = MemoryTokenStore()
    store.save(ORG, Tokens(access_token="old", expires_at=time.time() + 300, refresh_token="r1"))
    conn = OrgConnection(ORG, token_store=store, http=httpx.Client())
    assert conn.access_token() == "old"
    # another connection refreshed meanwhile: this one's 401 must not throw that away
    store.save(ORG, Tokens(access_token="newer", expires_at=time.time() + 300, refresh_token="r2"))
    conn.invalidate()
    assert conn.access_token() == "newer"


def test_a_sign_in_reads_the_org_info_and_discovery_again(monkeypatch):
    """The agent keeps one connection per org: a sign-in follows an org whose issuer changed."""
    from tgzr.orgs.connect import signin

    issuer = {"now": "https://old-id.test"}

    def respond(req: httpx.Request, i: int) -> httpx.Response:
        url = str(req.url)
        if url == f"{ORG}/info":
            auth = {"issuer": issuer["now"], "client_id": "desktop", "audience": "a", "scopes": ["openid"]}
            return httpx.Response(200, json={"auth": auth})
        if url.endswith("/.well-known/openid-configuration"):
            base = url.removesuffix("/.well-known/openid-configuration")
            return httpx.Response(200, json={"issuer": base, "token_endpoint": f"{base}/token"})
        return httpx.Response(404)

    seen = []
    monkeypatch.setattr(signin, "native_login", lambda **kw: seen.append(kw["meta"]["issuer"]) or Tokens("t", 0))
    conn = OrgConnection(ORG, token_store=MemoryTokenStore(), http=Recorder(respond).client())
    conn.login()
    issuer["now"] = "https://new-id.test"  # the org moved to another identity provider
    conn.login()
    assert seen == ["https://old-id.test", "https://new-id.test"]


def test_a_browser_sign_in_can_be_cancelled():
    """A provider that refuses the redirect URI never comes back: the wait can be cancelled."""
    from tgzr.orgs.connect import SignInCancelled, native_login

    cancel = threading.Event()
    meta = {"authorization_endpoint": "https://id.test/authorize", "token_endpoint": "https://id.test/token"}
    threading.Timer(0.2, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(SignInCancelled, match="cancelled"):
        native_login(
            meta=meta,
            client_id="c",
            scopes=[],
            audience=None,
            http=httpx.Client(),
            open_browser=lambda _url: None,
            timeout=30,
            cancel=cancel,
        )
    assert time.monotonic() - started < 5


def test_the_callback_page_is_dark_with_the_logo_and_favicon():
    from tgzr.orgs.connect.signin import callback_page

    ok = callback_page().decode()
    assert "Signed in" in ok and "<svg" in ok and "data:image/png;base64," in ok and "#121212" in ok
    failed = callback_page("access_denied: <the user said no>").decode()
    assert "Sign-in failed" in failed and "&lt;the user said no&gt;" in failed and "<the user" not in failed


def test_the_browser_gets_the_page_and_the_login_its_code():
    from tgzr.orgs.connect.signin import _LoopbackReceiver

    receiver = _LoopbackReceiver()
    try:
        r = httpx.get(receiver.redirect_uri + "?code=c1&state=s1")
        assert r.status_code == 200 and "Signed in" in r.text and r.headers["content-type"].startswith("text/html")
        assert receiver.wait(5) == {"code": "c1", "state": "s1"}
    finally:
        receiver.close()


class _Browser:
    """One browser tab: it follows what the pages and the provider tell it."""

    def __init__(self, refuse_silent: bool = False) -> None:
        self.refuse_silent = refuse_silent
        self.asked: list[dict[str, str]] = []  # what the provider got
        self.pages: list[str] = []
        self.opened = 0
        self.closed = threading.Event()

    def open(self, url: str) -> None:
        self.opened += 1
        threading.Thread(target=self._go, args=(url,), daemon=True).start()

    def _go(self, url: str | None) -> None:
        while url:
            if url.startswith("https://id.test/authorize"):  # the provider: the user is known
                q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
                self.asked.append(q)
                refused = self.refuse_silent and q.get("prompt") == "none"
                answer = "error=login_required" if refused else f"code=code-{q['client_id']}"
                url = f"{q['redirect_uri']}?{answer}&state={q['state']}"
                continue
            r = httpx.get(url, timeout=10)
            if r.status_code == 302:
                url = r.headers["location"]
                continue
            self.pages.append(r.text)
            url = str(httpx.URL(url).join("/next")) if "url=/next" in r.text else None
        self.closed.set()


def _login(name: str, **kw):
    from tgzr.orgs.connect import native_login

    def token(request: httpx.Request) -> httpx.Response:
        form = urllib.parse.parse_qs(request.content.decode())
        if name == "broken":
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(200, json={"access_token": f"{form['client_id'][0]}:{form['code'][0]}"})

    return native_login(
        meta={"authorization_endpoint": "https://id.test/authorize", "token_endpoint": "https://id.test/token"},
        client_id=name,
        scopes=[],
        audience=None,
        http=httpx.Client(transport=httpx.MockTransport(token)),
        timeout=10,
        **kw,
    )


@pytest.mark.parametrize("refused", [False, True])
def test_several_sign_ins_in_one_browser_tab(refused):
    from tgzr.orgs.connect import LoginError, SignInTab

    browser, tab = _Browser(refuse_silent=refused), SignInTab(wait=10)
    assert _login("first", open_browser=browser.open, tab=tab).access_token == "first:code-first"
    if refused:  # the provider would have to ask something: it does not, and the tab goes on
        with pytest.raises(LoginError, match="login_required"):
            _login("second", open_browser=tab.open, tab=tab, silent=True)
    else:
        assert _login("second", open_browser=tab.open, tab=tab, silent=True).access_token == "second:code-second"
    tab.finish()
    assert browser.closed.wait(10)
    assert browser.opened == 1  # the browser was opened once
    assert [q.get("prompt") for q in browser.asked] == [None, "none"]
    assert ["One moment" in page for page in browser.pages] == [True, True, False]
    assert "Signed in" in browser.pages[-1] and "You can close this window" in browser.pages[-1]


def test_the_tab_says_when_the_sign_in_failed_after_the_browser_came_back():
    from tgzr.orgs.connect import LoginError, SignInTab

    browser, tab = _Browser(), SignInTab(wait=10)
    with pytest.raises(LoginError, match="invalid_grant") as e:
        _login("broken", open_browser=browser.open, tab=tab)
    tab.finish(str(e.value))
    assert browser.closed.wait(10)
    assert "Sign-in failed" in browser.pages[-1] and "invalid_grant" in browser.pages[-1]


def test_only_the_first_answer_of_the_provider_counts():
    from tgzr.orgs.connect import SignInTab
    from tgzr.orgs.connect.signin import _LoopbackReceiver

    tab = SignInTab(wait=10)
    receiver = _LoopbackReceiver(tab=tab)
    assert "One moment" in httpx.get(receiver.redirect_uri + "?code=a&state=s").text
    assert httpx.get(receiver.redirect_uri + "?code=b&state=s").status_code == 404
    assert receiver.wait(5) == {"code": "a", "state": "s"}
    tab.finish()


def test_a_tab_nobody_continues_ends_by_itself():
    from tgzr.orgs.connect import SignInTab

    browser, tab = _Browser(), SignInTab(wait=0.3)
    _login("first", open_browser=browser.open, tab=tab)
    assert browser.closed.wait(5) and "You can close this window" in browser.pages[-1]
