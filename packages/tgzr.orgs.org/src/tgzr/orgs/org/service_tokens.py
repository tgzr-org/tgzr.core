"""Org-signed service tokens and service credentials (V3-D55).

Services and supervised reactors never get IdP clients. The org:

* issues a **service credential** at ``services create``: a client id
  (``tgzr-svc-...``) and a secret shown once; the org keeps only its SHA-256
  (the secret is 256 random bits, so a fast hash is enough);
* exchanges it at ``POST /services/token`` (client credentials, Basic or form)
  for a **service token**: a short JWT signed with the org's own key
  (``service_signing_key``), header
  ``typ: tgzr-service+jwt``, ``kid: tgzr-svc-<fingerprint>``, ``sub`` = the
  service id, valid ``service_token_minutes`` (default 15);
* refuses a service token at once when its service is removed (checked on
  each request); a token minted for a supervised reactor also names the
  reactor and the host, checked the same way.

The same key signs what this org tells **other orgs**, each with its own ``typ`` so that none
passes for another: **org tokens** (``tgzr-org+jwt``, V3-D90), with which it calls a linked org,
and the **statements** of its modules (``tgzr-statement+jwt``, V3-D89). The other org checks them
with the public key (:func:`verify_org_token`, :func:`verify_statement`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

__all__ = [
    "CLIENT_ID_PREFIX",
    "ORG_ISSUER",
    "ORG_TOKEN_SECONDS",
    "ORG_TOKEN_TYPE",
    "SERVICE_TOKEN_TYPE",
    "STATEMENT_TYPE",
    "ServiceTokenError",
    "ServiceTokens",
    "UnknownKey",
    "claimed_org",
    "hash_secret",
    "is_org_token",
    "is_service_token",
    "load_or_create_key",
    "new_client_id",
    "new_secret",
    "public_jwk",
    "secret_matches",
    "verify_org_token",
    "verify_statement",
]

SERVICE_TOKEN_TYPE = "tgzr-service+jwt"
STATEMENT_TYPE = "tgzr-statement+jwt"  # what a module of this org states to another org (V3-D89)
ORG_TOKEN_TYPE = "tgzr-org+jwt"  # this org, calling a linked org (V3-D90)
ORG_TOKEN_SECONDS = 300
KID_PREFIX = "tgzr-svc-"
CLIENT_ID_PREFIX = "tgzr-svc-"
# The issuer of principals no identity provider knows: services whose credential the org issued,
# and linked orgs (their subject is their address).
ORG_ISSUER = "tgzr-org"


log = logging.getLogger("tgzr.orgs.org.service_tokens")


class ServiceTokenError(Exception):
    """A service token or credential that is not valid here."""


class UnknownKey(ServiceTokenError):
    """The key is not among the signing org's published ones (it may have been replaced)."""


def load_or_create_key(pem: str | None, path: Path) -> Ed25519PrivateKey:
    """The signing key from ``pem`` (the setting), else from ``path``, else a new
    one written to ``path`` (mode 0600). A key that cannot be written is kept in
    memory only: tokens then end with the process (logged)."""
    raw = pem or (path.read_text(encoding="utf-8") if path.is_file() else None)
    if raw:
        key = serialization.load_pem_private_key(raw.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ServiceTokenError("service_signing_key must be an Ed25519 private key (PEM)")
        return key
    key = Ed25519PrivateKey.generate()
    data = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o600)
        log.info("generated the service token signing key %s", path)
    except OSError as e:
        log.warning("could not save the service token signing key to %s (%s): tokens end with this process", path, e)
    return key


def new_client_id() -> str:
    return CLIENT_ID_PREFIX + secrets.token_hex(8)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def secret_matches(secret: str, secret_hash: str | None) -> bool:
    return bool(secret_hash) and hmac.compare_digest(hash_secret(secret), str(secret_hash))


def _kid(public: bytes) -> str:
    return KID_PREFIX + hashlib.sha256(public).hexdigest()[:16]


def public_jwk(key: str) -> dict[str, Any]:
    """The JWK of an org's public key, given as its 32 bytes in base64url (a JWK's ``x``)."""
    try:
        raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
    except ValueError as e:
        raise ServiceTokenError("not an Ed25519 public key") from e
    if len(raw) != 32:
        raise ServiceTokenError("not an Ed25519 public key")
    return {"kty": "OKP", "crv": "Ed25519", "x": key, "kid": _kid(raw), "use": "sig", "alg": "EdDSA"}


def is_org_token(token: str) -> bool:
    try:
        return jwt.get_unverified_header(token).get("typ") == ORG_TOKEN_TYPE
    except jwt.PyJWTError:
        return False


def claimed_org(token: str) -> str:
    """The address an org token says it comes from. Nothing is checked: it only tells whose key
    to check the token with."""
    try:
        return str(jwt.decode(token, options={"verify_signature": False}).get("iss") or "")
    except jwt.PyJWTError as e:
        raise ServiceTokenError("malformed org token") from e


def is_service_token(token: str) -> bool:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return False
    return header.get("typ") == SERVICE_TOKEN_TYPE or str(header.get("kid") or "").startswith(KID_PREFIX)


class ServiceTokens:
    """Issues and verifies this org's service tokens."""

    def __init__(self, key: Ed25519PrivateKey, issuer: str, ttl_minutes: float = 15.0) -> None:
        self._key = key
        self.issuer = issuer
        self.ttl = ttl_minutes * 60
        public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.kid = _kid(public)
        self.public_key = base64.urlsafe_b64encode(public).rstrip(b"=").decode()

    def issue(self, service_id: str, *, app: str = "", reactor: str = "", host: str = "") -> tuple[str, datetime]:
        """``host``: the id of the host a supervised reactor runs on, or ``org``."""
        now = int(time.time())
        exp = now + int(self.ttl)
        claims: dict[str, Any] = {
            "iss": self.issuer,
            "aud": self.issuer,
            "sub": service_id,
            "iat": now,
            "exp": exp,
            "jti": secrets.token_hex(8),
        }
        if app:
            claims["app"] = app
        if reactor:
            claims["reactor"] = reactor
        if host:
            claims["host"] = host
        token = jwt.encode(claims, self._key, algorithm="EdDSA", headers={"kid": self.kid, "typ": SERVICE_TOKEN_TYPE})
        return token, datetime.fromtimestamp(exp, UTC)

    def verify(self, token: str, *, leeway: float = 30) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise ServiceTokenError("malformed service token") from e
        if header.get("alg") != "EdDSA" or header.get("typ") != SERVICE_TOKEN_TYPE:
            raise ServiceTokenError("not a service token of this org")
        if header.get("kid") != self.kid:
            raise ServiceTokenError("this service token was signed by another key (another org, or a replaced key)")
        try:
            return jwt.decode(
                token,
                key=self._key.public_key(),
                algorithms=["EdDSA"],
                audience=self.issuer,
                issuer=self.issuer,
                leeway=leeway,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as e:
            raise ServiceTokenError("this service token expired") from e
        except jwt.PyJWTError as e:
            raise ServiceTokenError(f"invalid service token: {e}") from e

    def org_token(self, address: str, audience: str) -> str:
        """This org (at ``address``) calling the linked org at the address ``audience`` (V3-D90)."""
        now = int(time.time())
        claims = {
            "iss": address,
            "sub": address,
            "aud": audience,
            "iat": now,
            "exp": now + ORG_TOKEN_SECONDS,
            "jti": secrets.token_hex(8),
        }
        return jwt.encode(claims, self._key, algorithm="EdDSA", headers={"kid": self.kid, "typ": ORG_TOKEN_TYPE})

    def sign_statement(self, module: str, audience: str, claims: Mapping[str, Any], *, issuer: str) -> str:
        """A statement of this org's ``module`` for another org (module API 3.1): a JWT signed with
        the same key as the service tokens but of its own type, so neither passes for the other.
        It does not expire: the reader decides what an old statement is worth."""
        reserved = {"iss", "aud", "module", "iat", "jti"} & set(claims)
        if reserved:
            raise ValueError(f"reserved claims: {', '.join(sorted(reserved))}")
        body = {
            **claims,
            "iss": issuer,
            "aud": audience,
            "module": module,
            "iat": int(time.time()),
            "jti": secrets.token_hex(8),
        }
        return jwt.encode(body, self._key, algorithm="EdDSA", headers={"kid": self.kid, "typ": STATEMENT_TYPE})

    def jwk(self) -> dict[str, Any]:
        return public_jwk(self.public_key)


def _verify(
    token: str, jwks: Mapping[str, Any], what: str, *, typ: str, issuer: str, audience: str, require: list[str]
) -> dict[str, Any]:
    """The claims of a token of the type ``typ`` that the org ``issuer`` signed for ``audience``."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as e:
        raise ServiceTokenError(f"malformed {what}") from e
    if header.get("alg") != "EdDSA" or header.get("typ") != typ:
        raise ServiceTokenError(f"not {'an' if what[0] in 'aeiou' else 'a'} {what} of an org")
    key = next((k for k in jwks.get("keys") or [] if k.get("kid") == header.get("kid")), None)
    if key is None:
        raise UnknownKey(f"this {what} was not signed with a key of {issuer}")
    try:
        return jwt.decode(
            token,
            key=jwt.PyJWK.from_dict(dict(key)).key,
            algorithms=["EdDSA"],
            audience=audience,
            issuer=issuer,
            leeway=60,
            options={"require": require},
        )
    except jwt.PyJWTError as e:
        raise ServiceTokenError(f"invalid {what}: {e}") from e


def verify_org_token(token: str, jwks: Mapping[str, Any], *, issuer: str, audience: str) -> dict[str, Any]:
    """The claims of the token with which the org at ``issuer`` calls the org at ``audience``."""
    return _verify(
        token,
        jwks,
        "org token",
        typ=ORG_TOKEN_TYPE,
        issuer=issuer,
        audience=audience,
        require=["iss", "aud", "sub", "iat", "exp"],
    )


def verify_statement(token: str, jwks: Mapping[str, Any], *, issuer: str, audience: str, module: str) -> dict[str, Any]:
    """The claims of a statement that ``issuer``'s ``module`` signed for ``audience``, checked with
    the issuer's published keys (``GET /.well-known/jwks.json``)."""
    claims = _verify(
        token,
        jwks,
        "statement",
        typ=STATEMENT_TYPE,
        issuer=issuer,
        audience=audience,
        require=["iss", "aud", "iat"],
    )
    if claims.get("module") != module:
        raise ServiceTokenError(f"this statement comes from the module {claims.get('module')!r}, not {module!r}")
    return claims
