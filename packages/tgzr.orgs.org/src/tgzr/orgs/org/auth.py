"""Authentication and authorization (spec: Authentication, authorization and security).

The org is an OAuth 2 resource server trusting ONE configured OIDC issuer.

* Tokens are validated with PyJWT: signature via the issuer's JWKS (refetched
  when an unknown ``kid`` appears, i.e. key rotation, rate-limited), plus
  ``iss``, ``aud``, ``exp`` and ``nbf``. Only asymmetric algorithms are allowed.
* A user is the pair (issuer, subject), never an email address.
* Org roles come from the user's org membership (D52, :mod:`.members`):
  a bound member is found by (issuer, subject); the first sign-in claims an
  invitation by verified email. Roles grant permissions. Apps are not authorized separately: the desktop client signs in
  once and shares its token with every app (D37).
* Deny by default: :meth:`Principal.allows` is the single policy check, called
  by the command bus, the query bus, the log endpoint and subscriptions.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import jwt
from jwt import PyJWK, PyJWKSet
from tgzr.orgs.org.roles import RoleBook
from tgzr.orgs.org.settings import OrgSettings

if TYPE_CHECKING:
    from tgzr.orgs.org.members import Membership

ALLOWED_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "EdDSA"]

# Org-level permissions (not owned by any module).
PERM_EVENTS_READ = "org:events:read"
PERM_SUBJECTS_ERASE = "org:subjects:erase"
PERM_BLOBS_READ = "org:blobs:read"
PERM_BLOBS_WRITE = "org:blobs:write"
PERM_FOLLOWERS_ADMIN = "org:followers:admin"  # dead letters, skip/retry/rebuild (V3-D6)
PERM_TOKENS_ADMIN = "org:tokens:admin"  # manage org API tokens over HTTP / admin UI (D40)
ORG_PERMISSIONS = (PERM_EVENTS_READ, PERM_SUBJECTS_ERASE, PERM_BLOBS_READ, PERM_BLOBS_WRITE, PERM_TOKENS_ADMIN)
# The built-in 'org' module (D46) declares org:roles:read and org:roles:admin.
# Not a permission but a requirement any valid caller meets, like GET /modules.
# Only tgzr.orgs.org's built-in modules may declare it (D48: edge_requirements).
# It can never be granted: it does not match the '<ns>:<action>' form.
AUTHENTICATED = "authenticated"

API_TOKEN_PREFIX = "tgzr_"  # org-issued API tokens (tgzr.orgs.org.tokens), not JWTs


class AuthError(Exception):
    """401: missing, malformed or invalid credentials."""


class Forbidden(Exception):
    """403: authenticated but not permitted."""


class NotAMember(Forbidden):
    """403: a valid token, but no active org membership (D52). The message
    is the reason, shown to the user."""


def _grants(granted: Iterable[str], perm: str) -> bool:
    for g in granted:
        if g == "*" or g == perm:
            return True
        if g.endswith(":*") and perm.startswith(g[:-1]):
            return True
    return False


@dataclass(frozen=True)
class Principal:
    issuer: str
    subject: str
    app: str
    roles: frozenset[str] = frozenset()
    permissions: frozenset[str] = frozenset()
    claims: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def actor(self) -> str:
        return f"{self.issuer}|{self.subject}"

    def allows(self, permission: str) -> bool:
        return permission == AUTHENTICATED or _grants(self.permissions, permission)

    def require(self, permission: str) -> None:
        if not self.allows(permission):
            raise Forbidden(permission)


def system_principal(name: str, permissions: Iterable[str] = ("*",)) -> Principal:
    """For in-process actors (reactions, CLI maintenance)."""
    return Principal(
        issuer="org",
        subject=name,
        app="org",
        roles=frozenset({"system"}),
        permissions=frozenset(permissions),
    )


class JWKSCache:
    """Keys by kid. Refetches on unknown kid, at most every ``min_refresh`` s."""

    def __init__(self, fetch: Callable[[], dict], ttl: float = 600, min_refresh: float = 30):
        self._fetch = fetch
        self._ttl = ttl
        self._min_refresh = min_refresh
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        jwks = PyJWKSet.from_dict(self._fetch())
        self._keys = {k.key_id: k for k in jwks.keys if k.key_id}
        self._fetched_at = time.monotonic()

    def get(self, kid: str) -> PyJWK:
        with self._lock:
            age = time.monotonic() - self._fetched_at
            if not self._keys or age > self._ttl or (kid not in self._keys and age > self._min_refresh):
                self._refresh()
            try:
                return self._keys[kid]
            except KeyError:
                raise AuthError("unknown signing key") from None


class Authenticator:
    """Validates access tokens; builds the Principal.

    Roles come from the org membership (``members``). A first sign-in needs
    the ``email``, ``email_verified`` and ``name`` claims: from the access
    token, or, when it lacks them, from the issuer's UserInfo endpoint, called
    with the (already validated) access token. The UserInfo ``sub`` must equal
    the token's ``sub`` (OIDC Core 5.3.2). Answers are cached per token until
    it expires, at most ``userinfo_cache_seconds``; if UserInfo cannot be
    reached the request is refused (fail closed)."""

    def __init__(
        self,
        settings: OrgSettings,
        jwks_fetch: Callable[[], dict] | None = None,
        userinfo_fetch: Callable[[str], dict] | None = None,
        api_tokens: Callable[[str], Principal] | None = None,
        roles: RoleBook | None = None,
        members: Membership | None = None,
    ):
        self.settings = settings
        # Effective roles (D46); without a database, the ROLE_PERMISSIONS seed.
        self.roles = roles if roles is not None else RoleBook(settings.role_permissions)
        self._api_tokens = api_tokens
        self.members = members  # None: no org database, nobody is a member
        self._jwks = JWKSCache(jwks_fetch or self._fetch_jwks)
        self._userinfo_fetch = userinfo_fetch or self._fetch_userinfo
        self._meta: dict | None = None
        self._userinfo_cache: dict[str, tuple[float, dict]] = {}
        self._userinfo_lock = threading.Lock()

    # -- discovery -------------------------------------------------------

    def _discovery(self) -> dict:
        if self._meta is None:
            with httpx.Client(timeout=5, follow_redirects=False) as http:
                disc = http.get(self.settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration")
                disc.raise_for_status()
                meta = disc.json()
            if meta.get("issuer") != self.settings.oidc_issuer:
                raise AuthError(
                    f"issuer mismatch: OIDC_ISSUER is {self.settings.oidc_issuer!r} but the provider's "
                    f"discovery document says {meta.get('issuer')!r} (OIDC requires an exact match, "
                    "including any trailing slash)"
                )
            self._meta = meta
        return self._meta

    def _fetch_jwks(self) -> dict:
        url = self.settings.oidc_jwks_url or self._discovery()["jwks_uri"]
        with httpx.Client(timeout=5, follow_redirects=False) as http:
            resp = http.get(url)
            resp.raise_for_status()
            return resp.json()

    def _fetch_userinfo(self, token: str) -> dict:
        url = self.settings.oidc_userinfo_url or self._discovery().get("userinfo_endpoint")
        if not url:
            raise AuthError("the provider publishes no userinfo_endpoint; set OIDC_USERINFO_URL")
        with httpx.Client(timeout=5, follow_redirects=False) as http:
            resp = http.get(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        if resp.status_code in (401, 403):
            raise AuthError(f"UserInfo refused the access token ({resp.status_code}); it needs the 'openid' scope")
        resp.raise_for_status()
        if "json" not in resp.headers.get("content-type", ""):
            raise AuthError("UserInfo returned a signed/encrypted response; only JSON is supported")
        return resp.json()

    def _userinfo(self, token: str, claims: dict[str, Any]) -> dict[str, Any]:
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        with self._userinfo_lock:
            hit = self._userinfo_cache.get(key)
            if hit and hit[0] > now:
                return hit[1]
        try:
            info = self._userinfo_fetch(token)
        except AuthError:
            raise
        except Exception as e:  # fail closed
            raise AuthError(f"UserInfo unavailable: {e}") from e
        if str(info.get("sub")) != str(claims["sub"]):
            raise AuthError("UserInfo 'sub' does not match the access token")
        until = min(float(claims["exp"]), now + self.settings.userinfo_cache_seconds)
        with self._userinfo_lock:
            if len(self._userinfo_cache) > 10_000:
                self._userinfo_cache = {k: v for k, v in self._userinfo_cache.items() if v[0] > now}
            self._userinfo_cache[key] = (until, info)
        return info

    # -- validation ------------------------------------------------------

    def authenticate(self, token: str) -> Principal:
        if not isinstance(token, str):
            raise AuthError("malformed token")
        if token.startswith(API_TOKEN_PREFIX):  # org-issued API token (D40); JWTs start with "ey"
            if self._api_tokens is None:
                raise AuthError("API tokens are not accepted here")
            return self._api_tokens(token)
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise AuthError("malformed token") from e
        alg = header.get("alg")
        if alg not in ALLOWED_ALGORITHMS:
            raise AuthError("algorithm not allowed")
        kid = header.get("kid")
        if not kid:
            raise AuthError("token has no kid")
        key = self._jwks.get(kid)
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=[alg],
                audience=self.settings.oidc_audience,
                issuer=self.settings.oidc_issuer,
                leeway=self.settings.oidc_leeway_seconds,
                options={"require": ["exp", "iss", "aud", "sub"], "verify_nbf": True},
            )
        except jwt.PyJWTError as e:
            raise AuthError(str(e)) from e
        return self.principal_from_claims(claims, lambda: self.profile(token, claims))

    def profile(self, token: str, claims: dict[str, Any]) -> dict[str, Any]:
        """The ``email``, ``email_verified`` and ``name`` claims: the access
        token's, completed from UserInfo when ``email`` or ``email_verified``
        is missing."""
        if "email" in claims and "email_verified" in claims:
            return claims
        return {**claims, **self._userinfo(token, claims)}

    def principal_from_claims(
        self, claims: dict[str, Any], profile: Callable[[], dict[str, Any]] | None = None
    ) -> Principal:
        """Raises :class:`NotAMember` when the identity has no active membership."""
        if self.members is None:
            raise NotAMember("this org has no membership store")
        issuer, subject = claims["iss"], str(claims["sub"])
        roles = self.members.roles_for(issuer, subject, profile or (lambda: claims))
        perms = self.roles.permissions_for(roles)
        app = str(claims.get("azp") or claims.get("client_id") or "")
        return Principal(
            issuer=issuer,
            subject=subject,
            app=app,
            roles=roles,
            permissions=perms,
            claims=claims,
        )
