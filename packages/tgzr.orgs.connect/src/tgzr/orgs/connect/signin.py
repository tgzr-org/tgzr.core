"""Sign-in for people: OAuth 2 authorization code + PKCE for native apps, token stores.

Kept from V2 (identity.md: the agent and standalone tools reuse this code).

* :meth:`OrgConnection.login`: authorization code + PKCE (RFC 8252/7636) with a
  loopback redirect on 127.0.0.1 and a random port.
* Token storage in the operating system's credential store (``keyring``),
  one entry per org URL, so a client can be connected to several orgs at once.
  A ``scope`` (the agent passes its home) gives each scope its own sign-ins.
* :class:`SignInTab`: several sign-ins in one browser tab.
* :meth:`OrgConnection.access_token` refreshes under one lock per org (per process).
* :meth:`OrgConnection.userinfo`: the user's OIDC UserInfo claims.

An :class:`OrgConnection` is a :class:`~tgzr.orgs.connect.tokens.TokenSource`,
so ``OrgSession(url, OrgConnection(url))`` calls the org as the signed-in user.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol

import httpx

__all__ = [
    "KeyringTokenStore",
    "LoginError",
    "MemoryTokenStore",
    "OrgConnection",
    "SignInTab",
    "TokenStore",
    "Tokens",
    "discover",
    "native_login",
    "pkce_pair",
    "token_request",
]


class LoginError(Exception):
    """``status``: the token endpoint's HTTP status when it refused (0 otherwise);
    ``error``: its OAuth error code (``invalid_grant``...), when given."""

    def __init__(self, message: str = "", status: int = 0, error: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.error = error


class SignInCancelled(LoginError):
    """A browser sign-in was cancelled before the browser came back (a newer sign-in
    replaced it, the user cancelled it, or the agent is stopping)."""


@dataclass
class Tokens:
    access_token: str
    expires_at: float
    refresh_token: str | None = None
    scope: str = ""

    def expired(self, margin: float = 30) -> bool:
        return time.time() > self.expires_at - margin


class TokenStore(Protocol):
    def load(self, org_url: str) -> Tokens | None: ...
    def save(self, org_url: str, tokens: Tokens) -> None: ...
    def delete(self, org_url: str) -> None: ...


class KeyringTokenStore:
    """OS credential store (macOS Keychain, Windows Credential Locker,
    Secret Service on Linux) via the ``keyring`` package.

    Entries are in the service ``tgzr.orgs.org``, keyed by the org URL, or by
    ``<org URL> home:<scope>`` with a ``scope``: the agent passes its home folder, so
    two homes of one OS user sign in to an org separately (V3-D87)."""

    SERVICE = "tgzr.orgs.org"

    def __init__(self, scope: str | None = None) -> None:
        self.scope = scope or None
        try:
            self._kr: Any = importlib.import_module("keyring")
        except ImportError:
            raise LoginError(
                "the OS credential store needs the keyring package: install tgzr.orgs.connect[keyring], "
                "or pass token_store=MemoryTokenStore()"
            ) from None

    def key(self, org_url: str) -> str:
        """The keyring entry's name for ``org_url``."""
        return f"{org_url} home:{self.scope}" if self.scope else org_url

    def load(self, org_url: str) -> Tokens | None:
        raw = self._kr.get_password(self.SERVICE, self.key(org_url))
        return Tokens(**json.loads(raw)) if raw else None

    def save(self, org_url: str, tokens: Tokens) -> None:
        self._kr.set_password(self.SERVICE, self.key(org_url), json.dumps(asdict(tokens)))

    def delete(self, org_url: str) -> None:
        try:
            self._kr.delete_password(self.SERVICE, self.key(org_url))
        except self._kr.errors.PasswordDeleteError:
            pass


class MemoryTokenStore:
    """For tests and short-lived tools."""

    def __init__(self) -> None:
        self.data: dict[str, Tokens] = {}

    def load(self, org_url: str) -> Tokens | None:
        return self.data.get(org_url)

    def save(self, org_url: str, tokens: Tokens) -> None:
        self.data[org_url] = tokens

    def delete(self, org_url: str) -> None:
        self.data.pop(org_url, None)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, S256 code_challenge), RFC 7636."""
    verifier = _b64url(secrets.token_bytes(48))  # 64 chars, within 43..128
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TGZR sign-in</title>{head}
<link rel="icon" type="image/png" href="data:image/png;base64,{favicon}">
<style>
html, body {{ height: 100%; margin: 0; }}
body {{ display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1.5rem;
  background: #121212; color: #e0e0e0; font-family: system-ui, sans-serif; text-align: center; }}
svg {{ width: 160px; height: 160px; }}
h1 {{ font-size: 1.4rem; font-weight: 500; margin: 0; }}
p {{ margin: 0; opacity: 0.7; }}
</style></head>
<body>{logo}<h1>{title}</h1><p>{text}</p></body></html>
"""


def callback_page(error: str = "", more: bool = False) -> bytes:
    """The page the browser shows when the provider sends it back: dark, the TGZR logo
    and favicon (inline: the loopback server answers one request only). ``more``: it goes on
    to ``/next`` by itself (:class:`SignInTab`)."""
    import html
    from importlib.resources import files

    assets = files("tgzr.orgs.connect") / "signin_page"
    logo = (assets / "tgzr_logo.svg").read_text(encoding="utf-8")
    favicon = base64.b64encode((assets / "favicon-32x32.png").read_bytes()).decode("ascii")
    head = '<meta http-equiv="refresh" content="0;url=/next">' if more else ""
    if more:
        title, text = "Signed in", "One moment: signing in to the orgs your apps use..."
    elif error:
        title, text = "Sign-in failed", f"{html.escape(error)}. You can close this window and try again."
    else:
        title, text = "Signed in", "You can close this window."
    return _PAGE.format(head=head, favicon=favicon, logo=logo, title=title, text=text).encode("utf-8")


class SignInTab:
    """The browser tab of a sign-in, kept for the next ones: one tab for several orgs::

        tab = SignInTab()
        first.login(tab=tab)
        second.login(open_browser=tab.open, tab=tab, silent=True)
        tab.finish()

    Each sign-in's page stays a moment (at most ``wait`` seconds) and asks its loopback server
    where to go: to the next sign-in (:meth:`open`), or nowhere, everything is done (:meth:`finish`)."""

    def __init__(self, wait: float = 90) -> None:
        self.wait = wait
        self._moved = threading.Condition()
        self._url: str | None = None
        self._finished = False
        self.error = ""

    def open(self, url: str) -> None:
        """Send the tab to ``url``."""
        with self._moved:
            self._url = url
            self._moved.notify_all()

    def finish(self, error: str = "") -> None:
        """The page is the last one; ``error``: the sign-in failed after the browser came back."""
        with self._moved:
            self.error = error
            self._finished = True
            self._moved.notify_all()

    def next(self) -> str | None:
        """Where the waiting page goes, once known; None: it is the last one."""
        with self._moved:
            self._moved.wait_for(lambda: self._url is not None or self._finished, self.wait)
            url, self._url = self._url, None
            return url


class _LoopbackReceiver:
    """One-shot HTTP server on 127.0.0.1:<random port> receiving the redirect. With a ``tab``, it
    also answers the ``/next`` its page then asks, and ends after that; ``silent``: a refusal is not
    shown, the tab goes on."""

    def __init__(self, port: int = 0, tab: SignInTab | None = None, silent: bool = False) -> None:
        self.result: dict[str, str] = {}
        self._left = threading.Event()  # nothing more to answer
        self._tab_wait = tab.wait if tab is not None else 0.0
        self._done = threading.Event()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/next" and tab is not None and receiver._done.is_set():
                    url = tab.next()
                    if url is None:
                        self._page(callback_page(tab.error))
                    else:
                        self.send_response(302)
                        self.send_header("Location", url)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    receiver._left.set()
                    return
                if parsed.path != "/callback" or receiver._done.is_set():  # one answer only
                    self.send_response(404)
                    self.end_headers()
                    return
                result = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                receiver.result = result
                error = result.get("error", "")
                if error and result.get("error_description"):
                    error = f"{error}: {result['error_description']}"
                more = tab is not None and (silent or not error)
                if not more:
                    receiver._left.set()
                receiver._done.set()  # before the page asks for /next
                self._page(callback_page(error, more=more))

            def _page(self, body: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class's name
                pass

        # Threads: a browser may open a connection it does not use yet.
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.timeout = 0.2  # handle_request returns now and then: _serve sees the end
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_port}/callback"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        until: float | None = None
        while not self._left.is_set() and (until is None or time.monotonic() < until):
            self.server.handle_request()
            if until is None and self._tab_wait and self._done.is_set():
                until = time.monotonic() + self._tab_wait  # the browser may have been closed
        self.server.server_close()

    def wait(self, timeout: float, cancel: threading.Event | None = None) -> dict[str, str]:
        deadline = time.monotonic() + timeout
        while not self._done.wait(0.1 if cancel is not None else timeout):
            if cancel is not None and cancel.is_set():
                raise SignInCancelled("sign-in cancelled")
            if time.monotonic() >= deadline:
                raise LoginError("timed out waiting for the browser sign-in")
        return self.result

    def close(self) -> None:
        """Nobody waits for the redirect any more; a page that has to go on still can."""
        if not self._done.is_set():
            self._left.set()
        self._done.set()


def discover(issuer: str, http: httpx.Client) -> dict[str, Any]:
    """The issuer's OIDC discovery document (issuer must match)."""
    base = issuer.rstrip("/")
    r = http.get(f"{base}/.well-known/openid-configuration")
    r.raise_for_status()
    meta = r.json()
    if meta.get("issuer", "").rstrip("/") != base:
        raise LoginError(f"issuer mismatch in discovery document: {meta.get('issuer')!r} != {issuer!r}")
    return meta


def token_request(meta: dict[str, Any], form: dict[str, str], http: httpx.Client) -> Tokens:
    r = http.post(meta["token_endpoint"], data=form)
    if r.status_code != 200:
        try:
            error = str(r.json().get("error") or "")
        except Exception:  # noqa: BLE001 - not JSON
            error = ""
        raise LoginError(f"token endpoint: {r.status_code} {r.text}", r.status_code, error)
    body = r.json()
    return Tokens(
        access_token=body["access_token"],
        expires_at=time.time() + float(body.get("expires_in", 300)),
        refresh_token=body.get("refresh_token") or form.get("refresh_token"),
        scope=body.get("scope", ""),
    )


def native_login(
    *,
    meta: dict[str, Any],
    client_id: str,
    scopes: list[str],
    audience: str | None,
    http: httpx.Client,
    open_browser: Callable[[str], Any] = webbrowser.open,
    timeout: float = 300,
    redirect_port: int = 0,
    on_url: Callable[[str], Any] | None = None,
    cancel: threading.Event | None = None,
    tab: SignInTab | None = None,
    silent: bool = False,
) -> Tokens:
    """Authorization code + PKCE (S256) with a loopback redirect
    ``http://127.0.0.1:<port>/callback`` (RFC 8252). ``redirect_port=0`` picks
    a free port; set it for providers that only accept exact redirect URIs.
    ``cancel``: set it to stop waiting for the browser (:class:`SignInCancelled`); a
    provider that refuses the redirect URI never comes back.
    ``tab``: keep the browser's tab for a next sign-in. ``silent``: the provider may show nothing
    (``prompt=none``): it knows the user already, or it refuses (``login_required``)."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    receiver = _LoopbackReceiver(redirect_port, tab, silent)
    try:
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": receiver.redirect_uri,
            # The scopes the org publishes in /info (e.g. "email", "profile"); permissions
            # come from the user's relations in the org, not from scopes (D37).
            "scope": " ".join(dict.fromkeys(scopes or ["openid", "offline_access"])),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if audience:
            params["audience"] = audience
        if silent:
            params["prompt"] = "none"
        url = f"{meta['authorization_endpoint']}?{urllib.parse.urlencode(params)}"
        if on_url:
            on_url(url)
        open_browser(url)
        result = receiver.wait(timeout, cancel)
    finally:
        receiver.close()
    if "error" in result:
        raise LoginError(f"{result['error']}: {result.get('error_description', '')}")
    if not secrets.compare_digest(result.get("state", ""), state):
        raise LoginError("state mismatch (possible CSRF); sign-in aborted")
    return token_request(
        meta,
        {
            "grant_type": "authorization_code",
            "code": result["code"],
            "redirect_uri": receiver.redirect_uri,
            "client_id": client_id,
            "code_verifier": verifier,
        },
        http,
    )


_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _refresh_lock(org_url: str) -> threading.Lock:
    """The lock of ``org_url``'s token refresh, shared by every connection to it in this process."""
    with _REFRESH_LOCKS_GUARD:
        return _REFRESH_LOCKS.setdefault(org_url, threading.Lock())


class OrgConnection:
    """A desktop app's connection to ONE org. Create one per org."""

    def __init__(
        self,
        org_url: str,
        *,
        client_id: str | None = None,
        token_store: TokenStore | None = None,
        http: httpx.Client | None = None,
    ):
        """A signed-in user's connection. Headless processes use
        :class:`~tgzr.orgs.connect.ClientCredentials` (services) or
        :class:`~tgzr.orgs.connect.StaticToken` (tools, tests) instead."""
        self.org_url = org_url.rstrip("/")
        self._client_id = client_id
        self.store = token_store if token_store is not None else KeyringTokenStore()
        self.http = http or httpx.Client(timeout=10)
        self._info: dict[str, Any] | None = None
        self._oidc: dict[str, Any] | None = None
        self._handed_out: str | None = None  # the access token access_token() returned last

    # -- discovery -------------------------------------------------------

    def info(self) -> dict[str, Any]:
        info = self._info
        if info is None:
            r = self.http.get(f"{self.org_url}/info")
            r.raise_for_status()
            info = self._info = r.json()
        return info

    def _oidc_meta(self) -> dict[str, Any]:
        if self._oidc is None:
            self._oidc = discover(self.info()["auth"]["issuer"], self.http)
        return self._oidc

    @property
    def client_id(self) -> str:
        return self._client_id or self.info()["auth"]["client_id"]

    # -- sign-in ----------------------------------------------------------

    def login(
        self,
        open_browser: Callable[[str], Any] = webbrowser.open,
        timeout: float = 300,
        redirect_port: int = 0,
        cancel: threading.Event | None = None,
        tab: SignInTab | None = None,
        silent: bool = False,
    ) -> Tokens:
        """Sign in (``cancel``, ``tab``, ``silent``: see :func:`native_login`). The org's /info and its issuer's discovery document are read again first:
        a long-lived connection (the agent's) must follow an org that changed its identity
        provider, which a sign-in is the way to recover from."""
        self._info = None
        self._oidc = None
        tokens = native_login(
            meta=self._oidc_meta(),
            client_id=self.client_id,
            scopes=self.info()["auth"].get("scopes") or [],
            audience=self.info()["auth"]["audience"],
            http=self.http,
            open_browser=open_browser,
            timeout=timeout,
            redirect_port=redirect_port,
            cancel=cancel,
            tab=tab,
            silent=silent,
        )
        self.store.save(self.org_url, tokens)
        return tokens

    def _token_request(self, form: dict[str, str]) -> Tokens:
        return token_request(self._oidc_meta(), form, self.http)

    def access_token(self) -> str:
        tokens = self.store.load(self.org_url)
        if tokens is None:
            raise LoginError("not signed in to this org; call login()")
        if tokens.expired():
            # One refresh at a time per org in this process: the threads that
            # waited use the tokens it stored instead of refreshing again.
            with _refresh_lock(self.org_url):
                tokens = self.store.load(self.org_url)
                if tokens is None:
                    raise LoginError("not signed in to this org; call login()")
                if tokens.expired():
                    if not tokens.refresh_token:
                        raise LoginError("session expired; call login()")
                    tokens = self._token_request(
                        {
                            "grant_type": "refresh_token",
                            "refresh_token": tokens.refresh_token,
                            "client_id": self.client_id,
                        }
                    )
                    self.store.save(self.org_url, tokens)
        self._handed_out = tokens.access_token
        return tokens.access_token

    def invalidate(self) -> None:
        """Forget the access token this connection handed out last (the org refused
        it), so the next :meth:`access_token` refreshes. The refresh token is kept.

        If another connection to this org has already stored a newer access
        token, it is left alone, so concurrent 401s cause one refresh, not one each.
        """
        with _refresh_lock(self.org_url):
            tokens = self.store.load(self.org_url)
            if tokens is not None and tokens.access_token == self._handed_out:
                self.store.save(self.org_url, replace(tokens, expires_at=0.0))

    def logout(self) -> None:
        self.store.delete(self.org_url)

    def userinfo(self) -> dict[str, Any]:
        """The signed-in user's OIDC UserInfo claims (``name``, ``email``,
        ``email_verified``, ``picture``, ... as the provider releases them for
        the org's scopes), from the issuer's ``userinfo_endpoint``.

        Raises ``LoginError`` when the provider publishes no UserInfo endpoint, ``httpx.HTTPStatusError`` when it refuses
        the token."""
        url = self._oidc_meta().get("userinfo_endpoint")
        if not url:
            raise LoginError("the identity provider publishes no userinfo_endpoint")
        r = self.http.get(url, headers={"Authorization": f"Bearer {self.access_token()}"})
        r.raise_for_status()
        return r.json()
