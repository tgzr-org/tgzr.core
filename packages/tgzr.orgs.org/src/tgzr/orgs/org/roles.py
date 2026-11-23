"""Effective org roles (D46): which permissions each org role grants.

* ``admin`` always exists and grants ``*``. It is built in: never stored,
  never seeded, and cannot be created, changed or deleted.
* The other roles come from the event log, through the built-in ``org``
  module's ``org.roles`` projection (table ``org_roles``).
* Until a role has ever been created through events, ``ROLE_PERMISSIONS``
  (the ``.env`` seed) is in effect instead. Once the projection holds any row,
  even a deleted role, only the events count.

Authentication reads a :class:`RoleBook` snapshot held in memory. It is
reloaded right after the projection applies a batch (same process), and at
most every ``ttl`` seconds otherwise (a projection run by another process).
A position that moves backwards means the projection is being rebuilt: the
previous snapshot is kept until it catches up, so a rebuild never falls back
to the seed.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable, Mapping
from typing import Literal

from sqlalchemy import JSON, Boolean, Column, Engine, MetaData, String, Table, select
from sqlalchemy.exc import SQLAlchemyError
from tgzr.orgs.org.projections import projection_positions

log = logging.getLogger(__name__)

ADMIN_ROLE = "admin"
ADMIN_PERMISSIONS: frozenset[str] = frozenset({"*"})
ROLES_PROJECTION = "org.roles"

RoleSource = Literal["seed", "events"]

roles_md = MetaData()
org_roles = Table(
    "org_roles",
    roles_md,
    Column("name", String(100), primary_key=True),
    Column("role_id", String(64), nullable=False),
    Column("permissions", JSON, nullable=False),
    Column("deleted", Boolean, nullable=False, default=False),
)


def seed_roles(role_permissions: Mapping[str, Iterable[str]]) -> dict[str, frozenset[str]]:
    """``ROLE_PERMISSIONS`` without ``admin`` (built in)."""
    seed = {}
    for name, perms in role_permissions.items():
        if name == ADMIN_ROLE:
            if set(perms) != ADMIN_PERMISSIONS:
                log.warning("ROLE_PERMISSIONS: 'admin' is built in (always '*'); %r is ignored", list(perms))
            continue
        seed[name] = frozenset(perms)
    return seed


class RoleBook:
    def __init__(
        self,
        role_permissions: Mapping[str, Iterable[str]],
        engine: Engine | None = None,
        ttl: float = 1.0,
    ):
        self.seed = seed_roles(role_permissions)
        self._engine = engine
        self._ttl = ttl
        self._lock = threading.Lock()
        self._position = -1  # projection position of the snapshot; -1: never loaded
        self._checked_at = 0.0
        self._roles: dict[str, frozenset[str]] = {}
        self._source: RoleSource = "seed"
        self._set(dict(self.seed), "seed")

    def _set(self, roles: dict[str, frozenset[str]], source: RoleSource) -> None:
        roles.pop(ADMIN_ROLE, None)
        self._roles = {ADMIN_ROLE: ADMIN_PERMISSIONS, **roles}
        self._source = source

    # -- reading ------------------------------------------------------------

    def snapshot(self) -> dict[str, frozenset[str]]:
        """Role name -> permissions, ``admin`` included."""
        self._maybe_refresh()
        return self._roles

    @property
    def source(self) -> RoleSource:
        self._maybe_refresh()
        return self._source

    def known(self) -> list[str]:
        return sorted(self.snapshot())

    def permissions_for(self, roles: Iterable[str]) -> frozenset[str]:
        snap = self.snapshot()
        return frozenset(p for r in roles for p in snap.get(r, ()))

    # -- refreshing -----------------------------------------------------------

    def _maybe_refresh(self) -> None:
        if self._engine is None or time.monotonic() - self._checked_at < self._ttl:
            return
        self.refresh()

    def refresh(self, *_: object) -> None:
        """Reload from the projection if it moved forward. Also used as the
        projection runner's ``on_advance`` listener."""
        if self._engine is None:
            return
        # One reloader at a time; the others keep using the current snapshot.
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._checked_at = time.monotonic()
            self._reload()
        except SQLAlchemyError as e:  # not migrated yet, database down: keep what we have
            log.debug("roles: cannot read %s: %s", ROLES_PROJECTION, e)
        finally:
            self._lock.release()

    def _reload(self) -> None:
        assert self._engine is not None
        with self._engine.connect() as conn:
            pos = conn.execute(
                select(projection_positions.c.position).where(projection_positions.c.name == ROLES_PROJECTION)
            ).scalar_one_or_none()
            if pos is None or pos == self._position:
                return
            if pos < self._position:
                return  # rebuilding: keep the snapshot until it catches up
            rows = conn.execute(select(org_roles)).all()
        self._position = pos
        if not rows:
            self._set(dict(self.seed), "seed")
        else:
            self._set({r.name: frozenset(r.permissions) for r in rows if not r.deleted}, "events")
