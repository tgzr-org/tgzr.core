"""Desktop-side helpers for talking to an org.

The typed API calls live in the generated ``tgzr.orgs.client`` package; this
package adds what OpenAPI cannot describe:

* :meth:`OrgConnection.login`: OAuth 2 authorization code + PKCE for native
  apps (RFC 8252/7636) with a loopback redirect on 127.0.0.1 and a random port.
* Token storage in the operating system's credential store (``keyring``),
  one entry per org URL, so a client can be connected to several organizations'
  orgs at once (spec: open question, decided).
* :meth:`OrgConnection.userinfo`: the user's OIDC UserInfo claims (name,
  email, picture) from the identity provider.
* :meth:`OrgConnection.subscribe`: the ``/subscribe`` WebSocket with
  automatic resume from the last position, so nothing is missed or repeated.
* Headless processes pass an org API token instead of signing in
  (``OrgConnection(url, api_token="tgzr_...")``, D40): no browser, keyring
  or identity provider involved.

Usage::

    conn = OrgConnection("https://org.acme.example")
    conn.login()                      # opens the browser once; tokens kept in the keyring
    client = conn.client()            # tgzr.orgs.client.AuthenticatedClient
    from tgzr.orgs.client.api.tasks import tasks_query_board
    rows = tasks_query_board.sync(client=client)
    for event in conn.subscribe(event_types=["tasks.Task.Created"]):
        ...

    # headless (a reactor, a script): a token from 'tgzr.orgs.org tokens create'
    conn = OrgConnection("https://org.acme.example", api_token=os.environ["TGZR_API_TOKEN"])
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Protocol

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect as ws_connect

from ._version import __version__

__all__ = [
    "__version__",
    "discover",
    "native_login",
    "token_request",
    "KeyringTokenStore",
    "LoginError",
    "MemoryTokenStore",
    "OrgConnection",
    "Tokens",
    "pkce_pair",
]


class LoginError(Exception):
    pass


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
    Secret Service on Linux) via the ``keyring`` package."""

    SERVICE = "tgzr.orgs.org"

    def __init__(self) -> None:
        import keyring  # optional dependency: pip install tgzr.orgs.connect[keyring]

        self._kr = keyring

    def load(self, org_url: str) -> Tokens | None:
        raw = self._kr.get_password(self.SERVICE, org_url)
        return Tokens(**json.loads(raw)) if raw else None

    def save(self, org_url: str, tokens: Tokens) -> None:
        self._kr.set_password(self.SERVICE, org_url, json.dumps(asdict(tokens)))

    def delete(self, org_url: str) -> None:
        try:
            self._kr.delete_password(self.SERVICE, org_url)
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


class _LoopbackReceiver:
    """One-shot HTTP server on 127.0.0.1:<random port> receiving the redirect."""

    def __init__(self, port: int = 0) -> None:
        self.result: dict[str, str] = {}
        self._done = threading.Event()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                receiver.result = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                body = b"<html><body>Signed in. You can close this window.</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                receiver._done.set()

            def log_message(self, *args: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", port), Handler)
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_port}/callback"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._done.is_set():
            self.server.handle_request()

    def wait(self, timeout: float) -> dict[str, str]:
        if not self._done.wait(timeout):
            raise LoginError("timed out waiting for the browser sign-in")
        return self.result

    def close(self) -> None:
        self._done.set()
        self.server.server_close()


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
        raise LoginError(f"token endpoint: {r.status_code} {r.text}")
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
) -> Tokens:
    """Authorization code + PKCE (S256) with a loopback redirect
    ``http://127.0.0.1:<port>/callback`` (RFC 8252). ``redirect_port=0`` picks
    a free port; set it for providers that only accept exact redirect URIs."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    receiver = _LoopbackReceiver(redirect_port)
    try:
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": receiver.redirect_uri,
            # The scopes the org publishes in /info (e.g. "email", "profile"); permissions
            # come from the user's roles, not from scopes (D37).
            "scope": " ".join(dict.fromkeys(scopes or ["openid", "offline_access"])),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if audience:
            params["audience"] = audience
        url = f"{meta['authorization_endpoint']}?{urllib.parse.urlencode(params)}"
        if on_url:
            on_url(url)
        open_browser(url)
        result = receiver.wait(timeout)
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
        api_token: str | None = None,
    ):
        """``api_token``: an org API token (D40) for headless use; then no
        sign-in, refresh or token store is used."""
        self.org_url = org_url.rstrip("/")
        self._client_id = client_id
        self.api_token = api_token
        if api_token is not None:
            token_store = token_store if token_store is not None else MemoryTokenStore()
        self.store = token_store if token_store is not None else KeyringTokenStore()
        self.http = http or httpx.Client(timeout=10)
        self._info: dict[str, Any] | None = None
        self._oidc: dict[str, Any] | None = None

    # -- discovery -------------------------------------------------------

    def info(self) -> dict[str, Any]:
        if self._info is None:
            r = self.http.get(f"{self.org_url}/info")
            r.raise_for_status()
            self._info = r.json()
        return self._info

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
    ) -> Tokens:
        tokens = native_login(
            meta=self._oidc_meta(),
            client_id=self.client_id,
            scopes=self.info()["auth"].get("scopes") or [],
            audience=self.info()["auth"]["audience"],
            http=self.http,
            open_browser=open_browser,
            timeout=timeout,
            redirect_port=redirect_port,
        )
        self.store.save(self.org_url, tokens)
        return tokens

    def _token_request(self, form: dict[str, str]) -> Tokens:
        return token_request(self._oidc_meta(), form, self.http)

    def access_token(self) -> str:
        if self.api_token is not None:
            return self.api_token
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
        return tokens.access_token

    def logout(self) -> None:
        self.store.delete(self.org_url)

    def userinfo(self) -> dict[str, Any]:
        """The signed-in user's OIDC UserInfo claims (``name``, ``email``,
        ``email_verified``, ``picture``, ... as the provider releases them for
        the org's scopes), from the issuer's ``userinfo_endpoint``.

        Raises ``LoginError`` when signed in with an API token or the provider
        publishes no UserInfo endpoint, ``httpx.HTTPStatusError`` when it refuses
        the token."""
        if self.api_token is not None:
            raise LoginError("an org API token has no OIDC UserInfo")
        url = self._oidc_meta().get("userinfo_endpoint")
        if not url:
            raise LoginError("the identity provider publishes no userinfo_endpoint")
        r = self.http.get(url, headers={"Authorization": f"Bearer {self.access_token()}"})
        r.raise_for_status()
        return r.json()

    # -- API -----------------------------------------------------------------

    def client(self) -> Any:
        """A generated-SDK client authenticated for this org."""
        from tgzr.orgs.client import AuthenticatedClient

        return AuthenticatedClient(base_url=self.org_url, token=self.access_token())

    def subscribe(
        self,
        after: int | None = 0,
        *,
        event_types: list[str] | None = None,
        aggregate_types: list[str] | None = None,
        aggregate_ids: list[str] | None = None,
        reconnect_delay: float = 1.0,
        stop: threading.Event | None = None,
        on_position: Callable[[int], Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield events in order, forever; reconnects and resumes from the last
        position or checkpoint, so nothing is missed or duplicated.
        ``after=None`` starts at the org's current head (only new events).

        ``on_position(p)`` is called when the stream moves past events that
        were not yielded (the starting head for ``after=None``, and checkpoints
        past filtered-out events). It is called from the consuming thread only
        after every yielded event before ``p`` was handled, so a consumer that
        saves both yielded positions and these can resume exactly."""
        ws_url = "ws" + self.org_url[4:] + "/subscribe" if self.org_url.startswith("http") else self.org_url
        position = after
        while not (stop and stop.is_set()):
            try:
                with ws_connect(ws_url) as ws:
                    ws.send(
                        json.dumps(
                            {
                                "token": self.access_token(),
                                "after": position,
                                "event_types": event_types or [],
                                "aggregate_types": aggregate_types or [],
                                "aggregate_ids": aggregate_ids or [],
                            }
                        )
                    )
                    while not (stop and stop.is_set()):
                        try:
                            msg = json.loads(ws.recv(timeout=1.0))
                        except TimeoutError:
                            continue
                        if msg["type"] == "event":
                            position = msg["event"]["position"]
                            yield msg["event"]
                        elif msg["type"] == "ready" and position is None:
                            position = msg["head"]
                            if on_position:
                                on_position(position)
                        elif msg["type"] == "checkpoint":
                            moved = position is None or msg["position"] > position
                            position = max(position or 0, msg["position"])
                            if moved and on_position:
                                on_position(position)
                        elif msg["type"] == "error":
                            if self.api_token is not None:
                                # A refresh cannot fix a revoked or expired API token.
                                raise LoginError(msg["detail"])
                            if "unauthorized" in msg["detail"] or "expired" in msg["detail"]:
                                break  # reconnect with a refreshed token
                            raise LoginError(msg["detail"])
            except (ConnectionClosed, OSError):
                pass
            if stop and stop.is_set():
                return
            time.sleep(reconnect_delay)
