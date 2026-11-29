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

import dataclasses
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
PERM_SERVICES_ADMIN = "org:services:admin"  # register, rotate and remove service principals (V3-D12)
PERM_SERVICES_READ = "org:services:read"
ORG_PERMISSIONS = (
    PERM_EVENTS_READ,
    PERM_SUBJECTS_ERASE,
    PERM_BLOBS_READ,
    PERM_BLOBS_WRITE,
    PERM_FOLLOWERS_ADMIN,
    PERM_SERVICES_ADMIN,
    PERM_SERVICES_READ,
)
# The built-in 'org' module (D46) declares org:roles:read and org:roles:admin.
# Not a permission but a requirement any valid caller meets, like GET /modules.
# Only tgzr.orgs.org's built-in modules may declare it (D48: edge_requirements).
# It can never be granted: it does not match the '<ns>:<action>' form.
AUTHENTICATED = "authenticated"

# V2's org-issued API tokens (D40) are gone (V3-D12); they are recognized only to
# refuse them with a clear reason.
REMOVED_TOKEN_PREFIX = "tgzr_"


class AuthError(Exception):
    """401: missing, malformed or invalid credentials."""


class Forbidden(Exception):
    """403: authenticated but not permitted. The message is the permission;
    ``object`` is the object it was checked on (api.md ``permission_denied``)."""

    def __init__(self, permission: str = "", object: str = "org:self"):  # noqa: A002 - the spec's word
        super().__init__(permission)
        self.permission = permission
        self.object = object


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
    # user, service, link (a linked org acting as an org) or system (identity.md "Principals").
    permissions: frozenset[str] = frozenset()
    claims: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)
    kind: str = "user"
    # kind "link": the link (cross-org.md); its access subject is org:link:<id>.
    link_id: str | None = None
    # A job token (V3-D33): the submitter, limited to this job's commands (claims["cmds"]).
    job_id: str | None = None

    @property
    def actor(self) -> str:
        return f"{self.issuer}|{self.subject}"

    def allows(self, permission: str) -> bool:
        return permission == AUTHENTICATED or _grants(self.permissions, permission)

    def require(self, permission: str, object: str = "org:self") -> None:  # noqa: A002 - api.md's word
        """Raise :class:`Forbidden` naming the permission and the object (M3 checks
        relations on the object; M2 checks the permission org-wide)."""
        if not self.allows(permission):
            raise Forbidden(permission, object)


def system_principal(name: str, permissions: Iterable[str] = ("*",)) -> Principal:
    """For in-process actors (reactions, CLI maintenance)."""
    return Principal(
        issuer="org",
        subject=name,
        app="org",
        roles=frozenset({"system"}),
        permissions=frozenset(permissions),
        kind="system",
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
        services: Any = None,
        roles: RoleBook | None = None,
        members: Membership | None = None,
        links: Any = None,
    ):
        self.settings = settings
        # Effective roles (D46); without a database, the ROLE_PERMISSIONS seed.
        self.roles = roles if roles is not None else RoleBook(settings.role_permissions)
        self.services = services  # ServiceBook: active service principals (V3-D12)
        self.members = members  # None: no org database, nobody is a member
        self.links = links  # LinkBook: linked orgs' principals (cross-org.md)
        self.job_tokens: Any = None  # JobTokens: this org's job tokens (V3-D33), set by the Org
        self.service_tokens: Any = None  # ServiceTokens (V3-D55), set by the Org
        # Checks a service token's reactor/host claims (V3-D55), set by the Org: raises AuthError.
        self.service_claim_check: Callable[[dict[str, Any]], None] | None = None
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

    def authenticate(self, token: str, *, allow_job: bool = False) -> Principal:
        """The principal of ``token``. A job token (V3-D33) is refused unless
        ``allow_job``: only the API's command and lock routes take one."""
        from tgzr.orgs.org.job_tokens import JobTokenError, is_job_token

        if isinstance(token, str) and is_job_token(token):
            if not allow_job or self.job_tokens is None:
                raise AuthError("a job token is accepted only for its job's commands (POST /commands)")
            try:
                claims = self.job_tokens.verify(token)
            except JobTokenError as e:
                raise AuthError(str(e)) from e
            issuer, subject = str(claims["sub"]).split("|", 1)
            # A job token never signs anyone in: its submitter must still be a service or an
            # active member (no invitation claimed, no open membership, no profile refresh).
            service = self.services.by_identity(issuer, subject) if self.services is not None else None
            if service is None:
                book = getattr(self.members, "book", None)
                rec = book.by_identity(issuer, subject) if book is not None else None
                if rec is None or rec.state == "removed":
                    raise NotAMember("the job's submitter is not a member of this org any more")
            base = self.principal_from_claims({"iss": issuer, "sub": subject}, lambda: {})
            return dataclasses.replace(
                base,
                app=f"job:{claims['job']}",
                job_id=str(claims["job"]),
                claims={"job": claims["job"], "cmds": list(claims["cmds"]), "lock": claims.get("lock", "")},
            )
        from tgzr.orgs.org.service_tokens import ServiceTokenError, is_service_token

        if isinstance(token, str) and self.service_tokens is not None and is_service_token(token):
            try:
                claims = self.service_tokens.verify(token)
            except ServiceTokenError as e:
                raise AuthError(str(e)) from e
            rec = self.services.by_id(str(claims["sub"])) if self.services is not None else None
            if rec is None:
                raise NotAMember("this service was removed from the org (its tokens are refused at once)")
            if self.service_claim_check is not None and (claims.get("reactor") or claims.get("host")):
                self.service_claim_check(claims)
            base = self.principal_from_claims({"iss": rec.issuer, "sub": rec.subject}, lambda: {})
            return dataclasses.replace(base, app=str(claims.get("app") or rec.client_id), claims=dict(claims))
        claims = self.verify(token)
        return self.principal_from_claims(claims, lambda: self.profile(token, claims))

    def verify(self, token: str) -> dict[str, Any]:
        """The validated claims of ``token`` (signature, ``iss``, ``aud``, ``exp``),
        without resolving a principal: an org asking for a link is nobody here yet.
        A token of another issuer says so (linking orgs with different issuers is refused)."""
        if not isinstance(token, str):
            raise AuthError("malformed token")
        if token.startswith(REMOVED_TOKEN_PREFIX):  # JWTs start with "ey"
            raise AuthError(
                "org API tokens were removed in tgzr V3: register a service "
                "('tgzr.orgs.org services create') and use its client credentials"
            )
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
        except jwt.InvalidIssuerError as e:
            raise AuthError(
                f"this token was issued by another identity provider than this org's ({self.settings.oidc_issuer})"
            ) from e
        except jwt.PyJWTError as e:
            raise AuthError(str(e)) from e
        return claims

    def profile(self, token: str, claims: dict[str, Any]) -> dict[str, Any]:
        """The ``email``, ``email_verified`` and ``name`` claims: the access
        token's, completed from UserInfo when ``email`` or ``email_verified``
        is missing."""
        if "email" in claims and "email_verified" in claims:
            return claims
        return {**claims, **self._userinfo(token, claims)}

    def display_profile(self, token: str, claims: dict[str, Any]) -> dict[str, str | None]:
        """What a UI shows for the person (``GET /me``): ``name``, ``display_name``,
        ``preferred_username`` and ``picture``. From the access token's claims,
        completed from UserInfo (cached) when the token lacks ``name``, ``picture``
        or ``preferred_username``. Unlike the sign-in, a UserInfo failure is not an
        error here: the display is poorer, nothing more."""
        merged = dict(claims)
        if not (merged.get("name") and merged.get("picture") and merged.get("preferred_username")):
            try:
                merged = {**claims, **self._userinfo(token, claims)}
            except AuthError:
                pass
        name = str(merged.get("name") or "").strip()
        email = str(merged.get("email") or "")
        display_name = name or email.partition("@")[0] or str(claims.get("sub", "")).split("|")[-1]
        return {
            "name": name,
            "display_name": display_name,
            "preferred_username": str(merged.get("preferred_username") or "").strip() or display_name,
            "picture": str(merged["picture"]) if merged.get("picture") else None,
        }

    def principal_from_claims(
        self, claims: dict[str, Any], profile: Callable[[], dict[str, Any]] | None = None
    ) -> Principal:
        """A registered service's client resolves to its service principal;
        anyone else must be a member. Raises :class:`NotAMember` otherwise."""
        issuer, subject = claims["iss"], str(claims["sub"])
        app = str(claims.get("azp") or claims.get("client_id") or "")
        svc = self.services.by_identity(issuer, subject) if self.services is not None else None
        if svc is not None:
            roles = frozenset(svc.roles)
            return Principal(
                issuer=issuer,
                subject=subject,
                app=app or svc.client_id,
                roles=roles,
                permissions=self.roles.permissions_for(roles),
                claims=claims,
                kind="service",
            )
        if self.services is not None and self.services.is_removed(issuer, subject):
            raise NotAMember(
                "this service was removed from the org; an admin can register it again "
                "('tgzr.orgs.org services create')"
            )
        link = self.links.by_peer(issuer, subject) if self.links is not None else None
        if link is not None:
            # A linked org acting as an org: only the relations its link was granted.
            return Principal(issuer=issuer, subject=subject, app=app, claims=claims, kind="link", link_id=link)
        if self.links is not None and self.links.is_former_peer(issuer, subject):
            raise NotAMember("the link with this org was revoked")
        if self.members is None:
            raise NotAMember("this org has no membership store")
        # A person: an invited member, or one who joined through open membership (V3-D38).
        roles = self.members.roles_for(issuer, subject, profile or (lambda: claims))
        perms = self.roles.permissions_for(roles)
        return Principal(issuer=issuer, subject=subject, app=app, roles=roles, permissions=perms, claims=claims)
