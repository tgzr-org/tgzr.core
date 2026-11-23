"""Org API tokens (D40): credentials the org issues itself, for headless
processes (reactors, scripts, CI) that cannot sign in through OIDC.

* A token is ``tgzr_<id>_<secret>``: a public 12-hex-character id used for
  lookup and a 32-byte random secret (base64url). The org stores only
  ``sha256(secret)`` (enough for a high-entropy secret) and compares it in
  constant time. The plaintext is returned once, when the token is created.
* A token carries **org roles**; its permissions are resolved from the
  current effective roles (D46: :class:`~tgzr.orgs.org.roles.RoleBook`) on
  every request, like a user's.
* Its principal is ``org|token:<id>`` with ``app`` = the token's name, so the
  event log records which token acted (D18).
* Created, listed and revoked through one :class:`TokenService`, used by the
  CLI (uncapped: it runs on the org host), the ``/admin/tokens`` API and the
  admin UI. Those two require ``org:tokens:admin``, may grant only roles whose
  permissions the caller holds, and refuse token principals as creators.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Engine, MetaData, String, Table, insert, select, update
from tgzr.orgs.org.auth import API_TOKEN_PREFIX, PERM_TOKENS_ADMIN, AuthError, Forbidden, Principal, _grants
from tgzr.orgs.org.roles import RoleBook
from tgzr.orgs.org.settings import OrgSettings

TOKEN_PREFIX = API_TOKEN_PREFIX
TOKEN_ISSUER = "org"
_TOKEN_RE = re.compile(r"^tgzr_([0-9a-f]{12})_([A-Za-z0-9_-]{43})$")
_INVALID = "invalid API token"  # one message for every failure: no oracle

_md = MetaData()
api_tokens = Table(
    "org_api_tokens",
    _md,
    Column("id", String(12), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("roles", JSON, nullable=False),
    Column("secret_hash", String(64), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", String(500), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=True),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
)


class TokenError(ValueError):
    """Invalid request (unknown role, bad name): HTTP 422."""


class UnknownToken(LookupError):
    """No token with that id: HTTP 404."""


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _aware(d: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes; everything we store is UTC.
    if d is not None and d.tzinfo is None:
        return d.replace(tzinfo=UTC)
    return d


def is_token_principal(p: Principal) -> bool:
    return p.issuer == TOKEN_ISSUER and p.subject.startswith("token:")


@dataclass(frozen=True)
class ApiToken:
    id: str
    name: str
    roles: list[str]
    created_at: datetime
    created_by: str
    expires_at: datetime | None
    revoked_at: datetime | None

    @property
    def status(self) -> str:
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at is not None and self.expires_at <= datetime.now(UTC):
            return "expired"
        return "active"

    @property
    def actor(self) -> str:
        return f"{TOKEN_ISSUER}|token:{self.id}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "roles": list(self.roles),
            "created_at": self.created_at,
            "created_by": self.created_by,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "status": self.status,
        }

    @classmethod
    def _from_row(cls, r: Any) -> ApiToken:
        return cls(
            id=r.id,
            name=r.name,
            roles=list(r.roles or []),
            created_at=_aware(r.created_at),  # type: ignore[arg-type]
            created_by=r.created_by,
            expires_at=_aware(r.expires_at),
            revoked_at=_aware(r.revoked_at),
        )


class TokenService:
    def __init__(self, engine: Engine, settings: OrgSettings, roles: RoleBook | None = None):
        self.engine = engine
        self.settings = settings
        self.roles = roles if roles is not None else RoleBook(settings.role_permissions)

    # -- policy ---------------------------------------------------------------

    def grantable_roles(self, grantor: Principal | None) -> list[str]:
        """Roles ``grantor`` may put on a new token (all of them for the CLI)."""
        snap = self.roles.snapshot()
        roles = sorted(snap)
        if grantor is None:
            return roles
        return [r for r in roles if all(_grants(grantor.permissions, p) for p in snap[r])]

    def _check_create(self, roles: list[str], grantor: Principal | None) -> None:
        snap = self.roles.snapshot()
        unknown = [r for r in roles if r not in snap]
        if unknown:
            raise TokenError(f"unknown role(s): {', '.join(unknown)} (known: {', '.join(sorted(snap))})")
        if grantor is None:
            return
        grantor.require(PERM_TOKENS_ADMIN)
        if is_token_principal(grantor):
            raise Forbidden("API tokens cannot create API tokens")
        allowed = set(self.grantable_roles(grantor))
        above = [r for r in roles if r not in allowed]
        if above:
            raise Forbidden(f"cannot grant role(s) beyond your own permissions: {', '.join(above)}")

    # -- management -------------------------------------------------------------

    def create(
        self,
        name: str,
        roles: list[str],
        *,
        created_by: str,
        expires_in: timedelta | None = None,
        grantor: Principal | None = None,
    ) -> tuple[ApiToken, str]:
        """Create a token; returns it with its plaintext (never stored).
        ``grantor`` is the API/UI caller (None = CLI, uncapped)."""
        name = name.strip()
        if not 1 <= len(name) <= 200:
            raise TokenError("name must be 1-200 characters")
        roles = list(dict.fromkeys(roles))
        if not roles:
            raise TokenError("a token needs at least one role")
        if expires_in is not None and expires_in <= timedelta(0):
            raise TokenError("expiry must be in the future")
        self._check_create(roles, grantor)
        token_id = secrets.token_hex(6)
        secret = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        tok = ApiToken(
            id=token_id,
            name=name,
            roles=roles,
            created_at=now,
            created_by=created_by,
            expires_at=now + expires_in if expires_in else None,
            revoked_at=None,
        )
        with self.engine.begin() as conn:
            conn.execute(
                insert(api_tokens).values(
                    id=tok.id,
                    name=tok.name,
                    roles=tok.roles,
                    secret_hash=_hash(secret),
                    created_at=tok.created_at,
                    created_by=tok.created_by,
                    expires_at=tok.expires_at,
                    revoked_at=None,
                )
            )
        return tok, f"{TOKEN_PREFIX}{token_id}_{secret}"

    def list(self) -> list[ApiToken]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(api_tokens).order_by(api_tokens.c.created_at, api_tokens.c.id))
            return [ApiToken._from_row(r) for r in rows]

    def get(self, token_id: str) -> ApiToken:
        with self.engine.connect() as conn:
            r = conn.execute(select(api_tokens).where(api_tokens.c.id == token_id)).first()
        if r is None:
            raise UnknownToken(f"unknown token {token_id!r}")
        return ApiToken._from_row(r)

    def revoke(self, token_id: str) -> ApiToken:
        """Idempotent: revoking twice keeps the first revocation time."""
        with self.engine.begin() as conn:
            conn.execute(
                update(api_tokens)
                .where(api_tokens.c.id == token_id, api_tokens.c.revoked_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
        return self.get(token_id)  # raises UnknownToken

    # -- authentication -----------------------------------------------------------

    def authenticate(self, token: str) -> Principal:
        m = _TOKEN_RE.match(token)
        if m is None:
            raise AuthError(_INVALID)
        token_id, secret = m.groups()
        with self.engine.connect() as conn:
            r = conn.execute(select(api_tokens).where(api_tokens.c.id == token_id)).first()
        # Compare even for an unknown id, so timing does not reveal which ids exist.
        expected = r.secret_hash if r is not None else "0" * 64
        if not hmac.compare_digest(_hash(secret), expected) or r is None:
            raise AuthError(_INVALID)
        tok = ApiToken._from_row(r)
        if tok.status != "active":
            raise AuthError(_INVALID)
        snap = self.roles.snapshot()
        roles = frozenset(x for x in tok.roles if x in snap)
        claims: dict[str, Any] = {"token_id": tok.id, "token_name": tok.name}
        if tok.expires_at is not None:
            claims["exp"] = tok.expires_at.timestamp()
        return Principal(
            issuer=TOKEN_ISSUER,
            subject=f"token:{tok.id}",
            app=tok.name,
            roles=roles,
            permissions=frozenset(p for x in roles for p in snap[x]),
            claims=claims,
        )


def parse_duration(text: str) -> timedelta:
    """``90d``, ``12h``, ``30m`` or a bare number of days."""
    m = re.fullmatch(r"\s*(\d+)\s*([dhm]?)\s*", text)
    if m is None or int(m.group(1)) == 0:
        raise TokenError(f"bad duration {text!r}: use e.g. 90d, 12h or 30m")
    n, unit = int(m.group(1)), m.group(2) or "d"
    return {"d": timedelta(days=n), "h": timedelta(hours=n), "m": timedelta(minutes=n)}[unit]
