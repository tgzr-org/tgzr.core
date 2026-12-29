"""Where an :class:`~tgzr.orgs.connect.OrgSession` gets its access tokens.

A token source is anything with ``access_token() -> str`` and
``invalidate() -> None`` (:class:`TokenSource`). The session asks for a token
before every request, and calls ``invalidate()`` once when the org answers
401, before retrying with a new one.

The sources (api.md, identity.md):

- :class:`~tgzr.orgs.connect.OrgConnection`: a person signed in with PKCE
  (standalone tools), refreshed with its refresh token;
- :class:`ClientCredentials`: a service (reactor, integration) with an IdP
  client id and secret, OAuth ``client_credentials`` grant (V3-D12);
- :class:`StaticToken`: a token obtained elsewhere (tests, one-off tools);
- **the desktop token broker** (V3-D14, milestone M4): the agent hands out
  short-lived access tokens over its local API (``GET /tokens/{org}?audience=...``),
  authenticated by a per-process secret. It will be one more class implementing
  :class:`TokenSource` (``access_token()`` asks the agent, ``invalidate()``
  tells it the token was refused); nothing else in the session changes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

import httpx

from .signin import LoginError, discover

__all__ = ["ClientCredentials", "StaticToken", "TokenSource", "person_of"]

AuthMethod = Literal["client_secret_basic", "client_secret_post"]


def person_of(token: str) -> str | None:
    """Whose access token it is: a key made from the provider and the person's id there, the
    same in every org of the provider, that names a folder and shows nobody's name. None: the
    token does not say. Read, not verified: the orgs verify it."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        issuer, subject = claims.get("iss"), claims.get("sub")
    except (IndexError, ValueError, AttributeError):
        return None
    if not issuer or not subject:
        return None
    return hashlib.sha256(json.dumps([str(issuer), str(subject)]).encode()).hexdigest()[:24]


@runtime_checkable
class TokenSource(Protocol):
    """Gives a session its bearer tokens."""

    def access_token(self) -> str:
        """A currently valid access token (fetch or refresh one if needed)."""
        ...

    def invalidate(self) -> None:
        """The org refused the last token: the next :meth:`access_token` must not return it."""
        ...


class StaticToken:
    """A fixed access token, for tests and short-lived tools. ``invalidate()`` does
    nothing: when the org refuses it, the request fails with ``unauthenticated``."""

    def __init__(self, token: str) -> None:
        if not token:
            raise ValueError("StaticToken needs a non-empty token")
        self._token = token

    def access_token(self) -> str:
        return self._token

    def invalidate(self) -> None:
        pass

    def __repr__(self) -> str:
        return "StaticToken(<hidden>)"


class ClientCredentials:
    """OAuth 2 client credentials (RFC 6749 section 4.4) for a service principal (V3-D12).

    Give either ``token_url`` or ``issuer``; with an issuer, the token endpoint
    is read from ``<issuer>/.well-known/openid-configuration`` on first use.
    ``audience`` is the org's audience (``/info`` publishes it, and
    :meth:`for_org` reads it for you); it is sent as the ``audience`` form
    parameter, which most IdPs need to issue a token for the org's API.

    The token is cached until ``refresh_margin`` seconds before it expires (at
    most half its lifetime), and fetched under one lock, so concurrent callers
    make one request. The secret is never put in ``repr()`` or errors.
    """

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        token_url: str | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        scope: str | None = None,
        auth_method: AuthMethod | None = None,
        refresh_margin: float = 60.0,
        http: httpx.Client | None = None,
    ) -> None:
        if not token_url and not issuer:
            raise ValueError(
                "ClientCredentials needs token_url= or issuer= (or use ClientCredentials.for_org(org_url, ...), "
                "which reads the issuer from the org's /info)"
            )
        if not client_id or not client_secret:
            raise ValueError("ClientCredentials needs a client_id and a client_secret (from 'services create')")
        self.client_id = client_id
        self._secret = client_secret
        self.issuer = issuer.rstrip("/") if issuer else None
        self.audience = audience
        self.scope = scope
        self.refresh_margin = refresh_margin
        self._token_url = token_url
        self._auth_method: AuthMethod | None = auth_method
        self._http = http or httpx.Client(timeout=10)
        self._lock = threading.Lock()
        self._token: str | None = None
        self._refresh_at = 0.0

    @classmethod
    def for_org(
        cls,
        org_url: str,
        client_id: str,
        client_secret: str,
        *,
        scope: str | None = None,
        http: httpx.Client | None = None,
    ) -> ClientCredentials:
        """Credentials for ``org_url``: a credential issued by the org (client id
        ``tgzr-svc-...``, V3-D55), exchanged at its ``POST /services/token``."""
        if not client_id.startswith("tgzr-svc-"):
            raise ValueError(
                f"{client_id!r} is not a client id issued by an org (tgzr-svc-...): "
                "ask the org admin for a service ('tgzr.orgs.org services create')"
            )
        client = http or httpx.Client(timeout=10)
        return cls(
            client_id, client_secret, token_url=f"{org_url.rstrip('/')}/services/token", scope=scope, http=client
        )

    # -- TokenSource -------------------------------------------------------

    def access_token(self) -> str:
        with self._lock:
            if self._token is None or time.time() >= self._refresh_at:
                self._fetch()
            assert self._token is not None
            return self._token

    def invalidate(self) -> None:
        with self._lock:
            self._token = None

    # -- internals -----------------------------------------------------------

    def _endpoint(self) -> tuple[str, AuthMethod]:
        if self._token_url is None or self._auth_method is None:
            methods: list[str] = []
            if self._token_url is None:
                assert self.issuer is not None
                meta = discover(self.issuer, self._http)
                if not meta.get("token_endpoint"):
                    raise LoginError(f"{self.issuer} publishes no token_endpoint in its discovery document")
                self._token_url = str(meta["token_endpoint"])
                methods = list(meta.get("token_endpoint_auth_methods_supported") or [])
            if self._auth_method is None:
                # client_secret_basic is the OAuth default; use post only if that is all the IdP lists.
                post_only = methods and "client_secret_basic" not in methods and "client_secret_post" in methods
                self._auth_method = "client_secret_post" if post_only else "client_secret_basic"
        return self._token_url, self._auth_method

    def _fetch(self) -> None:
        url, method = self._endpoint()
        form = {"grant_type": "client_credentials"}
        if self.audience:
            form["audience"] = self.audience
        if self.scope:
            form["scope"] = self.scope
        headers: dict[str, str] = {}
        if method == "client_secret_basic":
            # RFC 6749 2.3.1: form-urlencode id and secret before base64.
            pair = f"{urllib.parse.quote(self.client_id, safe='')}:{urllib.parse.quote(self._secret, safe='')}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        else:
            form["client_id"] = self.client_id
            form["client_secret"] = self._secret
        now = time.time()
        r = self._http.post(url, data=form, headers=headers)
        if r.status_code != 200:
            reason = r.text[:300]
            try:
                body: dict[str, Any] = r.json()
                reason = f"{body.get('error', '')}: {body.get('error_description', '')}".strip(": ")
            except ValueError:
                pass
            if r.status_code >= 500:
                raise LoginError(
                    f"the token endpoint failed ({r.status_code} {reason}): the problem is there, "
                    f"not the id or secret of client {self.client_id!r}; see the log of {url}"
                )
            raise LoginError(
                f"the token endpoint refused client {self.client_id!r} ({r.status_code} {reason}); "
                "check the client id and secret, and that the client may use the client_credentials grant"
            )
        body = r.json()
        token = body.get("access_token")
        if not token:
            raise LoginError(f"the token endpoint answered no access_token for client {self.client_id!r}")
        lifetime = float(body.get("expires_in") or 300)
        self._token = str(token)
        self._refresh_at = now + lifetime - min(self.refresh_margin, lifetime / 2)

    def __repr__(self) -> str:
        where = self._token_url or self.issuer
        return f"ClientCredentials(client_id={self.client_id!r}, at={where!r}, audience={self.audience!r})"


class FileTokens:
    """A token a supervisor keeps fresh in a file (V3-D55: supervised reactors). Read when it
    changed; the supervisor rewrites it well before the token expires."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._token: str | None = None
        self._mtime: int | None = None

    def access_token(self) -> str:
        try:
            mtime = self.path.stat().st_mtime_ns
            if self._token is None or mtime != self._mtime:
                self._token, self._mtime = self.path.read_text(encoding="utf-8").strip(), mtime
        except OSError as e:
            raise LoginError(f"no token in {self.path}: is the reactor's supervisor running? ({e})") from e
        if not self._token:
            raise LoginError(f"{self.path} is empty: is the reactor's supervisor running?")
        return self._token

    def invalidate(self) -> None:
        self._token = None
