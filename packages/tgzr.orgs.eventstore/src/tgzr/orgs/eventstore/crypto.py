"""Crypto-shredding of personal data (D28, D29), ported from tgzr.orgs.org/crypto.py.

- Each data subject has a random 256-bit key in ``subject_keys`` (a table
  separate from the log), wrapped (AES-GCM) with the org's master key, so a
  leaked database alone does not expose personal data.
- Personal fields are encrypted one by one with AES-256-GCM. The stored value
  is a self-describing marker ``{"__pd__": 1, "s": subject, "c": b64}``, so
  decryption never depends on the current event class.
- Erasure deletes the key and records the subject in ``erased_subjects``. Later
  reads return ``None`` for those fields, and new personal data for that
  subject is refused.

V3 adds :meth:`SqlKeyStore.get_many`: a batch of events looks up all its
subjects' keys in one query. There is still no cache across batches, so an
erasure done by another process applies at once.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Connection, Engine, delete, insert, select
from sqlalchemy.exc import IntegrityError

from .errors import SubjectErased
from .schema import erased_subjects, subject_keys

__all__ = [
    "MARKER",
    "SqlKeyStore",
    "decrypt_value",
    "encrypt_value",
    "generate_master_key",
    "is_marker",
]

MARKER = "__pd__"


def generate_master_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def _decode_master(master_key_b64: str) -> bytes:
    key = base64.b64decode(master_key_b64)
    if len(key) != 32:
        raise ValueError("master_key must be 32 bytes, base64-encoded")
    return key


class SqlKeyStore:
    """Keys in the org database, wrapped with the master key."""

    def __init__(self, engine: Engine, master_key_b64: str):
        self.engine = engine
        self._kek = AESGCM(_decode_master(master_key_b64))

    def _wrap(self, subject_id: str, key: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._kek.encrypt(nonce, key, subject_id.encode())

    def _unwrap(self, subject_id: str, blob: bytes) -> bytes:
        return self._kek.decrypt(blob[:12], blob[12:], subject_id.encode())

    def get(self, subject_id: str) -> bytes | None:
        """The subject's key, or None once erased (or never created)."""
        return self.get_many([subject_id]).get(subject_id)

    def get_many(self, subject_ids: Iterable[str], conn: Connection | None = None) -> dict[str, bytes | None]:
        """Keys of several subjects in one query; missing ones map to None."""
        wanted = sorted(set(subject_ids))
        if not wanted:
            return {}
        stmt = select(subject_keys.c.subject_id, subject_keys.c.wrapped_key).where(
            subject_keys.c.subject_id.in_(wanted)
        )
        if conn is None:
            with self.engine.connect() as own:
                rows = own.execute(stmt).all()
        else:
            rows = conn.execute(stmt).all()
        found: dict[str, bytes | None] = dict.fromkeys(wanted)
        for subject, blob in rows:
            found[str(subject)] = self._unwrap(str(subject), bytes(blob))
        return found

    def get_or_create(self, subject_id: str, conn: Connection | None = None) -> bytes:
        """The subject's key, created if missing. Refuses an erased subject.

        With ``conn``, works inside the caller's transaction (the append), so a
        key and the events encrypted with it commit together.
        """
        if conn is None:
            with self.engine.begin() as own:
                return self.get_or_create(subject_id, own)
        key = self.get_many([subject_id], conn).get(subject_id)
        if key is not None:
            return key
        erased = conn.execute(
            select(erased_subjects.c.subject_id).where(erased_subjects.c.subject_id == subject_id)
        ).first()
        if erased:
            raise SubjectErased(
                f"data subject {subject_id!r} was erased: personal data can no longer be written for it"
            )
        new_key = AESGCM.generate_key(bit_length=256)
        try:
            with conn.begin_nested():
                conn.execute(
                    insert(subject_keys).values(
                        subject_id=subject_id,
                        wrapped_key=self._wrap(subject_id, new_key),
                        created_at=datetime.now(UTC),
                    )
                )
        except IntegrityError:
            pass  # created concurrently; use the stored one
        key = self.get_many([subject_id], conn).get(subject_id)
        assert key is not None
        return key

    def erase(self, subject_id: str) -> bool:
        """Destroy the subject's key. Returns True if a key existed."""
        with self.engine.begin() as conn:
            res = conn.execute(delete(subject_keys).where(subject_keys.c.subject_id == subject_id))
            already = conn.execute(
                select(erased_subjects.c.subject_id).where(erased_subjects.c.subject_id == subject_id)
            ).first()
            if not already:
                conn.execute(insert(erased_subjects).values(subject_id=subject_id, erased_at=datetime.now(UTC)))
        return res.rowcount > 0

    def is_erased(self, subject_id: str) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(erased_subjects.c.subject_id).where(erased_subjects.c.subject_id == subject_id)
            ).first()
        return row is not None


def encrypt_value(key: bytes, subject_id: str, value: Any) -> dict[str, Any]:
    nonce = os.urandom(12)
    plaintext = json.dumps(value, separators=(",", ":")).encode()
    ct = AESGCM(key).encrypt(nonce, plaintext, subject_id.encode())
    return {MARKER: 1, "s": subject_id, "c": base64.b64encode(nonce + ct).decode()}


def is_marker(value: Any) -> bool:
    return isinstance(value, Mapping) and cast(Mapping[str, Any], value).get(MARKER) == 1


def decrypt_value(key: bytes | None, marker: Mapping[str, Any]) -> Any:
    if key is None:
        return None  # erased
    blob = base64.b64decode(str(marker["c"]))
    return json.loads(AESGCM(key).decrypt(blob[:12], blob[12:], str(marker["s"]).encode()))
