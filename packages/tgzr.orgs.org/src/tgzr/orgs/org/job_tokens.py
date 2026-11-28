"""Org-signed job tokens (identity.md "Farm jobs: delegated tokens", V3-D33).

A farm node must not hold a member's refresh token. When the submitter asks
(``jobs.token``), the org signs a short JWT with its own Ed25519 key:

* ``sub``: the submitter's actor (``<issuer>|<subject>``); ``job``: the job id;
  ``cmds``: the commands allowed (the job's farm commands); ``lock``: the
  job's lock hash; ``exp``.
* The header's ``typ`` is ``tgzr-job+jwt`` and its ``kid`` starts with
  ``tgzr-job-``: such a token is never checked against the identity
  provider's keys, nor an IdP token against this key.
* The org accepts it only on ``POST /commands`` and ``GET /locks/...``, only
  for the listed commands of that job, with the submitter's relations; the
  job's commands refuse it once the job is finished.

The key is the ``job_signing_key`` setting (``secrets/job_signing_key``, a
PEM); when it is not set the org generates one there. The public key is
published at ``GET /.well-known/jwks.json``.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

__all__ = ["JOB_TOKEN_TYPE", "KID_PREFIX", "JobTokenError", "JobTokens", "is_job_token"]

log = logging.getLogger("tgzr.orgs.org.job_tokens")

JOB_TOKEN_TYPE = "tgzr-job+jwt"
KID_PREFIX = "tgzr-job-"


class JobTokenError(Exception):
    """A job token that is not valid here (signature, issuer, expiry, shape)."""


def is_job_token(token: str) -> bool:
    """Whether ``token``'s header says it is a job token (unverified)."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return False
    return header.get("typ") == JOB_TOKEN_TYPE or str(header.get("kid") or "").startswith(KID_PREFIX)


def load_or_create_key(pem: str | None, path: Path) -> Ed25519PrivateKey:
    """The signing key from ``pem`` (the setting), else from ``path``, else a new
    one written to ``path`` (mode 0600). A key that cannot be written is kept in
    memory only: tokens then end with the process (logged)."""
    raw = pem or (path.read_text(encoding="utf-8") if path.is_file() else None)
    if raw:
        key = serialization.load_pem_private_key(raw.encode(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise JobTokenError("job_signing_key must be an Ed25519 private key (PEM)")
        return key
    key = Ed25519PrivateKey.generate()
    data = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o600)
        log.info("generated the job token signing key %s", path)
    except OSError as e:
        log.warning("could not save the job token signing key to %s (%s): job tokens end with this process", path, e)
    return key


class JobTokens:
    """Issues and verifies this org's job tokens."""

    def __init__(self, key: Ed25519PrivateKey, issuer: str, ttl_hours: float = 72.0) -> None:
        self._key = key
        self.issuer = issuer
        self.ttl = ttl_hours * 3600
        public = self.public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.kid = KID_PREFIX + hashlib.sha256(public).hexdigest()[:16]

    @property
    def public_key(self) -> Ed25519PublicKey:
        return self._key.public_key()

    def issue(self, *, actor: str, job_id: str, commands: Sequence[str], lock_hash: str) -> tuple[str, datetime]:
        if "|" not in actor:
            raise JobTokenError(f"not an actor: {actor!r}")
        now = int(time.time())
        exp = now + int(self.ttl)
        claims = {
            "iss": self.issuer,
            "aud": self.issuer,
            "sub": actor,
            "job": job_id,
            "cmds": list(commands),
            "lock": lock_hash,
            "iat": now,
            "exp": exp,
            "jti": secrets.token_hex(8),
        }
        token = jwt.encode(claims, self._key, algorithm="EdDSA", headers={"kid": self.kid, "typ": JOB_TOKEN_TYPE})
        return token, datetime.fromtimestamp(exp, UTC)

    def verify(self, token: str, *, leeway: float = 30) -> dict[str, Any]:
        """The token's claims, or :class:`JobTokenError`."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise JobTokenError("malformed job token") from e
        if header.get("alg") != "EdDSA" or header.get("typ") != JOB_TOKEN_TYPE:
            raise JobTokenError("not a job token of this org")
        if header.get("kid") != self.kid:
            raise JobTokenError("this job token was signed by another key (another org, or a replaced key)")
        try:
            claims = jwt.decode(
                token,
                key=self.public_key,
                algorithms=["EdDSA"],
                audience=self.issuer,
                issuer=self.issuer,
                leeway=leeway,
                options={"require": ["exp", "iss", "aud", "sub", "job", "cmds"]},
            )
        except jwt.ExpiredSignatureError as e:
            raise JobTokenError("this job token expired") from e
        except jwt.PyJWTError as e:
            raise JobTokenError(f"invalid job token: {e}") from e
        if not isinstance(claims.get("cmds"), list) or "|" not in str(claims["sub"]):
            raise JobTokenError("invalid job token claims")
        return claims

    def jwks(self) -> dict[str, Any]:
        """The public key, for ``GET /.well-known/jwks.json``."""
        jwk = jwt.algorithms.OKPAlgorithm.to_jwk(self.public_key, as_dict=True)
        jwk.update(kid=self.kid, use="sig", alg="EdDSA")
        return {"keys": [jwk]}
