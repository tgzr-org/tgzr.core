"""The one local access guard (identity.md "The local access guard", V3-D29).

ASGI middleware for every server bound to ``127.0.0.1``: org clients, the
agent API and the desktop's own pages. It replaces the three diverged V2
copies (launcher, nice_client, edge.home).

* **Host allowlist** on every HTTP request and WebSocket handshake (DNS
  rebinding): anything but the listed ``Host`` values gets 403.
* **Browsers:** the first access uses a one-time launch token
  (:class:`LaunchTokens`, 5 minutes) in ``?launch=``. It is swapped for an
  ``HttpOnly``, ``SameSite=Strict``, host-only cookie holding a random secret,
  and a tiny page that moves to the same URL without the token (that second
  navigation starts on 127.0.0.1, so the strict cookie is sent).
* **Processes:** ``Authorization: Bearer <secret>`` where the secret is one of
  :class:`Secrets` (per-process secrets given to children at spawn, and the
  per-user secret of the ``tgzr`` command line, :func:`user_secret`). The
  matching :class:`Principal` is put in ``scope["state"]["principal"]``.
* **Framing:** ``Content-Security-Policy: frame-ancestors`` lists only the
  allowed origins (the desktop's), ``'none'`` by default.
* With ``link_secret``, ``GET /_tgzr/launch-link`` with that bearer returns
  ``{"url": <a new one-time launch link>}``.

Secrets are never written into the home: ``instance.json`` carries only the
port and pid; children get their secret in their environment at spawn.
"""

from __future__ import annotations

import html
import json
import secrets as _secrets
import threading
import time
import urllib.parse
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from typing import Any

__all__ = [
    "LAUNCH_TTL",
    "LINK_PATH",
    "LaunchTokens",
    "LocalAccessGuard",
    "Principal",
    "Secrets",
    "local_hosts",
]

LAUNCH_TTL = 300.0  # seconds
LINK_PATH = "/_tgzr/launch-link"

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def local_hosts(port: int) -> set[str]:
    """The ``Host`` values a 127.0.0.1 server on ``port`` accepts."""
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


class LaunchTokens:
    """Single-use, short-lived launch tokens (shared by the app and its guard)."""

    def __init__(self) -> None:
        self._tokens: dict[str, float] = {}
        self._lock = threading.Lock()

    def issue(self, ttl: float = LAUNCH_TTL) -> str:
        token = _secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[token] = time.monotonic() + ttl
        return token

    def consume(self, token: str) -> bool:
        now = time.monotonic()
        with self._lock:
            for t, expires in list(self._tokens.items()):
                if expires < now:
                    del self._tokens[t]
            for t in list(self._tokens):
                if _secrets.compare_digest(t, token):
                    del self._tokens[t]
                    return True
        return False


@dataclass(frozen=True)
class Principal:
    """Who a bearer secret belongs to: ``kind`` is ``"user"`` (the command
    line), ``"process"`` (a child the server spawned) or ``"browser"``."""

    kind: str
    name: str = ""
    attrs: dict[str, str] = field(default_factory=dict[str, str], hash=False, compare=False)


class Secrets:
    """The bearer secrets a guard accepts, each with its :class:`Principal`.

    Thread-safe; secrets are compared in constant time."""

    def __init__(self) -> None:
        self._by_secret: dict[str, Principal] = {}
        self._lock = threading.Lock()

    def add(self, principal: Principal, secret: str | None = None) -> str:
        """Register ``secret`` (a new random one by default) and return it."""
        secret = secret or _secrets.token_urlsafe(32)
        with self._lock:
            self._by_secret[secret] = principal
        return secret

    def revoke(self, secret: str) -> None:
        with self._lock:
            self._by_secret.pop(secret, None)

    def check(self, secret: str) -> Principal | None:
        found: Principal | None = None
        with self._lock:
            items = list(self._by_secret.items())
        for known, principal in items:  # no early exit: constant time over the set
            if _secrets.compare_digest(known.encode(), secret.encode()):
                found = principal
        return found

    def __len__(self) -> int:
        return len(self._by_secret)


class LocalAccessGuard:
    """See the module. ``cookie_secret``: the cookie's value (default: a new
    random one); a ``--reload`` supervisor gives the same one to every restart."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        allowed_hosts: Iterable[str],
        secrets: Secrets | None = None,
        launch_tokens: LaunchTokens | None = None,
        cookie_name: str = "tgzr_local",
        cookie_secret: str | None = None,
        frame_ancestors: Iterable[str] = (),
        app_name: str = "TGZR",
        relaunch_hint: str = "open it again from TGZR",
        link_secret: str | None = None,
        link_url: Callable[[], str] | None = None,
        public_paths: Iterable[str] = (),
    ) -> None:
        if (link_secret is None) != (link_url is None):
            raise ValueError("link_secret and link_url go together")
        self.app = app
        self.allowed_hosts = set(allowed_hosts)
        self.secrets = secrets if secrets is not None else Secrets()
        self.launch_tokens = launch_tokens
        self.cookie_name = cookie_name
        self.cookie_secret = cookie_secret or _secrets.token_urlsafe(32)
        ancestors = " ".join(frame_ancestors) or "'none'"
        self.csp = f"frame-ancestors {ancestors}".encode()
        self.app_name = app_name
        self.relaunch_hint = relaunch_hint
        self.link_secret = link_secret
        self.link_url = link_url
        self.public_paths = set(public_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers: dict[str, list[str]] = {}
        for k, v in scope.get("headers", []):
            headers.setdefault(k.decode("latin-1").lower(), []).append(v.decode("latin-1"))
        host = (headers.get("host") or [""])[0]
        if host not in self.allowed_hosts:
            await self._deny(scope, receive, send, "unexpected Host header")
            return
        send = self._with_csp(send)
        path = scope.get("path", "")
        if scope["type"] == "http" and self.link_secret is not None and path == LINK_PATH:
            await self._link(scope, headers, send)
            return
        if path in self.public_paths:
            await self.app(scope, receive, send)
            return
        auth = (headers.get("authorization") or [""])[0]
        if auth.startswith("Bearer "):
            principal = self.secrets.check(auth.removeprefix("Bearer ").strip())
            if principal is not None:
                scope.setdefault("state", {})["principal"] = principal
                await self.app(scope, receive, send)
                return
            await self._deny(scope, receive, send, "unknown secret")
            return
        jar = SimpleCookie()
        try:
            jar.load("; ".join(headers.get("cookie", [])))
        except Exception:  # noqa: BLE001, S110 - a bad cookie header is just no cookie
            pass
        morsel = jar.get(self.cookie_name)
        if morsel is not None and _secrets.compare_digest(morsel.value.encode(), self.cookie_secret.encode()):
            scope.setdefault("state", {})["principal"] = Principal("browser")
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and self.launch_tokens is not None:
            query = urllib.parse.parse_qs(scope.get("query_string", b"").decode("latin-1"))
            launch = (query.pop("launch", None) or [""])[0]
            if launch and self.launch_tokens.consume(launch):
                await self._accept_launch(scope, query, send)
                return
        await self._deny(
            scope, receive, send, f"not opened by {self.app_name} (launch links work once; {self.relaunch_hint})"
        )

    def _with_csp(self, send: Send) -> Send:
        csp = self.csp

        async def wrapped(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), (b"content-security-policy", csp)]
            await send(message)

        return wrapped

    async def _accept_launch(self, scope: Scope, query: dict[str, list[str]], send: Send) -> None:
        target = scope.get("path", "/") or "/"
        if query:
            target += "?" + urllib.parse.urlencode(query, doseq=True)
        # Escape "<" so the target can never close the <script> element.
        script_target = json.dumps(target).replace("<", "\\u003c")
        body = (
            f"<!doctype html><meta charset=utf-8><title>{html.escape(self.app_name)}</title>"
            f"<script>location.replace({script_target})</script>"
        ).encode()
        cookie = f"{self.cookie_name}={self.cookie_secret}; HttpOnly; SameSite=Strict; Path=/"
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"text/html; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                    (b"set-cookie", cookie.encode()),
                    (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def _link(self, scope: Scope, headers: dict[str, list[str]], send: Send) -> None:
        auth = (headers.get("authorization") or [""])[0]
        ok = (
            scope.get("method") == "GET"
            and auth.startswith("Bearer ")
            and _secrets.compare_digest(auth.removeprefix("Bearer ").encode(), (self.link_secret or "").encode())
        )
        status, payload = (200, {"url": self.link_url()}) if ok and self.link_url else (403, {"detail": "forbidden"})
        await _send_json(send, status, payload)

    async def _deny(self, scope: Scope, receive: Receive, send: Send, reason: str) -> None:
        if scope["type"] == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 1008})
            return
        body = f"403 Forbidden: {reason}\n".encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


async def _send_json(send: Send, status: int, payload: Any) -> None:
    body = json.dumps(payload).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
