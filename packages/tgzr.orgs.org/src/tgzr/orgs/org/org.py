"""The org: wires the event store, modules, buses, followers and auth."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

from packaging.version import Version
from sqlalchemy import Column, DateTime, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.eventstore import EventFilter, EventStore, FollowerScheduler, SqlKeyStore
from tgzr.orgs.org import CLIENT_API_VERSION, MODULE_API_VERSION, __version__, migrations
from tgzr.orgs.org.auth import Authenticator, system_principal
from tgzr.orgs.org.blobs import LocalBlobStore
from tgzr.orgs.org.builtin import BUILTIN_MODULES
from tgzr.orgs.org.builtin.edge_requirements import EdgeRequirementsService
from tgzr.orgs.org.bus import CommandBus, PageBus, QueryBus
from tgzr.orgs.org.db import make_engine
from tgzr.orgs.org.members import MEMBERS_ACTOR, MEMBERS_PROJECTION, PERM_MEMBERS_ADMIN, MemberBook, Membership
from tgzr.orgs.org.modules.api import Module
from tgzr.orgs.org.modules.loader import ModuleRegistry, build_registry
from tgzr.orgs.org.projections import ModuleProjectionFollower, ProjectionManager, projection_positions
from tgzr.orgs.org.reactions import ReactionFollower, ReactionManager
from tgzr.orgs.org.roles import ROLES_PROJECTION, RoleBook
from tgzr.orgs.org.settings import OBSOLETE_SETTINGS, OIDC_SCOPES, OrgSettings, obsolete_settings

log = logging.getLogger(__name__)

_core_md = MetaData()
installed_modules = Table(
    "installed_modules",
    _core_md,
    Column("namespace", String(64), primary_key=True),
    Column("version", String(64), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


class OrgError(Exception):
    pass


class Org:
    def __init__(
        self,
        settings: OrgSettings,
        modules: list[Module] | None = None,
        *,
        jwks_fetch: Any = None,
        userinfo_fetch: Any = None,
    ):
        self.settings = settings
        cfg = settings.store_config()
        self.engine = make_engine(cfg)
        self.read_engine = make_engine(cfg, read_only=True)
        self.registry: ModuleRegistry = build_registry(settings, modules, builtins=BUILTIN_MODULES)
        self.keystore = (
            SqlKeyStore(self.engine, settings.master_key.get_secret_value()) if settings.master_key else None
        )
        self.store = EventStore(self.engine, keystore=self.keystore)
        self.commands = CommandBus(self.store, self.registry, settings.module_config)
        # One scheduler runs every follower of this process (V3-D6).
        self.followers = FollowerScheduler(
            self.store,
            [ModuleProjectionFollower(p) for p in self.registry.projections.values()]
            + [ReactionFollower(self.commands, spec) for spec in self.registry.reactions],
        )
        self.projections = ProjectionManager(self.followers, self.registry.projections)
        self.queries = QueryBus(
            self.read_engine, self.registry, self.projections, self.commands, settings.read_your_writes_timeout
        )
        self.pages = PageBus(
            self.read_engine,
            self.registry,
            self.projections,
            self.commands,
            self.store,
            settings.read_your_writes_timeout,
        )
        self.reactions = ReactionManager(self.followers, [s.follower_name for s in self.registry.reactions])
        for ns in self.registry.modules:
            mctx = self.commands.module_context(ns)
            mctx._projections = self.projections
            mctx._read_engine = self.read_engine
        # Effective org roles (D46), reloaded as soon as the roles projection moves.
        self.roles = RoleBook(settings.role_permissions, self.read_engine)
        self.projections.get(ROLES_PROJECTION).on_advance.append(self.roles.refresh)
        for builtin in BUILTIN_MODULES:
            self.commands.module_context(builtin.namespace).org = self
        self.edge_requirements = EdgeRequirementsService(settings, self.registry)
        # Org membership (D52), reloaded as soon as the members projection moves.
        self.member_book = MemberBook(self.read_engine)
        self.projections.get(MEMBERS_PROJECTION).on_advance.append(self.member_book.refresh)
        self.members = Membership(
            self.member_book, self.commands, refresh_every=settings.member_profile_refresh_seconds
        )
        # Service principals (V3-D12), reloaded as soon as their projection moves.
        from tgzr.orgs.org.builtin.services import SERVICES_PROJECTION, ServiceBook

        self.service_book = ServiceBook(self.read_engine)
        self.projections.get(SERVICES_PROJECTION).on_advance.append(self.service_book.refresh)
        self.authenticator = Authenticator(
            settings,
            jwks_fetch=jwks_fetch,
            userinfo_fetch=userinfo_fetch,
            services=self.service_book,
            roles=self.roles,
            members=self.members,
        )
        self.blobs = None
        if settings.blob_store == "local":
            self.blobs = LocalBlobStore(settings.blob_dir, settings.max_blob_bytes)
        self._started = False
        self._lagging_since: dict[str, float] = {}
        # tgzr.libs.telemetry setup, set by 'tgzr.orgs.org run' (None in tests and tools).
        self.telemetry: Any = None

    # -- schema --------------------------------------------------------

    def pending_migrations(self) -> list[str]:
        pending = []
        if not migrations.is_current(self.engine, "core", migrations.CORE_VERSIONS):
            return ["core", *self.registry.modules]
        installed = self._installed_versions()
        for ns, lm in self.registry.modules.items():
            m = lm.module
            if installed.get(ns) != m.version:
                pending.append(ns)
            elif m.migrations and not migrations.is_current(self.engine, ns, m.migrations):
                pending.append(ns)
        return pending

    def _installed_versions(self) -> dict[str, str]:
        with self.engine.connect() as conn:
            return {r.namespace: r.version for r in conn.execute(select(installed_modules))}

    def migrate(self) -> list[str]:
        """Bring core and every loaded module up to date. A module whose
        version changed runs its migrations, then rebuilds the projections it
        marks in ``rebuild_on_upgrade``. Downgrades are refused (restore a
        backup instead). Returns human-readable actions."""
        actions: list[str] = []
        migrations.upgrade(self.engine, "core", migrations.CORE_VERSIONS)
        installed = self._installed_versions()
        for ns, lm in self.registry.modules.items():  # registry is in dependency order
            m = lm.module
            old = installed.get(ns)
            if old is not None and Version(m.version) < Version(old):
                raise OrgError(f"{ns}: downgrade {old} -> {m.version} is not supported; restore a backup")
            if m.migrations:
                migrations.upgrade(self.engine, ns, m.migrations)
            with self.engine.begin() as conn:
                for pname in self.registry.projections_of(ns):
                    if not m.migrations:
                        self.registry.projections[pname].metadata.create_all(conn)
                    self.store.ensure_follower(pname, "projection", conn)
                now = datetime.now(UTC)
                if old is None:
                    conn.execute(insert(installed_modules).values(namespace=ns, version=m.version, updated_at=now))
                elif old != m.version:
                    conn.execute(
                        update(installed_modules)
                        .where(installed_modules.c.namespace == ns)
                        .values(version=m.version, updated_at=now)
                    )
            if old is None:
                actions.append(f"installed {ns} {m.version}")
            elif old != m.version:
                for pname in m.rebuild_on_upgrade:
                    self.projections.get(pname).rebuild()
                actions.append(
                    f"upgraded {ns} {old} -> {m.version}"
                    + (f", rebuilt {', '.join(m.rebuild_on_upgrade)}" if m.rebuild_on_upgrade else "")
                )
        return actions

    def drop_module(self, namespace: str, migrations_dir: Any = None) -> None:
        """Uninstall support: drop the module's projections (never its events)."""
        if migrations_dir:
            migrations.downgrade_to_base(self.engine, namespace, migrations_dir)
        with self.engine.begin() as conn:
            conn.execute(delete(projection_positions).where(projection_positions.c.name.like(f"{namespace}.%")))
            conn.execute(delete(installed_modules).where(installed_modules.c.namespace == namespace))

    # -- lifecycle -----------------------------------------------------

    def start(self) -> None:
        pending = self.pending_migrations()
        if pending:
            raise OrgError(f"Pending migrations for: {', '.join(pending)}. Run 'tgzr.orgs.org migrate'.")
        if (
            self.registry.projections
            and any(p.holds_personal_data for p in self.registry.projections.values())
            and self.keystore is None
        ):
            raise OrgError("A module stores personal data: configure master_key")
        # Outcomes of module changes the supervisor applied while we were
        # stopped (D47), recorded before anything else runs.
        from tgzr.orgs.org.builtin.module_changes import record_results

        record_results(self)
        self.bootstrap_admin()
        for name in obsolete_settings():
            log.warning("%s is ignored: %s", name, OBSOLETE_SETTINGS[name])
        self.followers.start()
        self._started = True

    def has_members(self) -> bool:
        """Whether anyone was ever invited (read from the log, not the projection)."""
        flt = EventFilter(event_types=frozenset({"org.Member.Invited"}))
        return bool(self.store.read(after=0, limit=1, filter=flt))

    def bootstrap_admin(self) -> str | None:
        """Invite ``admin_email`` as ``admin`` when the org has no members
        (D52). Returns the new member's id, or None."""
        email = (self.settings.admin_email or "").strip()
        if not email or self.has_members():
            return None
        who = system_principal(MEMBERS_ACTOR, (PERM_MEMBERS_ADMIN, "*"))
        res = self.commands.execute(who, "org.Member", "invite", {"email": email, "roles": ["admin"]})
        log.info("invited the bootstrap admin %s (TGZR_ORG_ADMIN_EMAIL)", email.lower())
        return res.aggregate_id

    def stop(self) -> None:
        if self._started:
            self.followers.stop()
            self._started = False

    def close(self) -> None:
        self.stop()
        self.store.close()
        self.engine.dispose()
        self.read_engine.dispose()

    def catch_up(self) -> None:
        """Run every follower until the log is fully processed (tests, CLI).
        Reactions may append events, so loop until nothing moves."""
        self.followers.setup()
        self.followers.run_until_idle()

    # -- data protection -------------------------------------------------

    def erase_subject(self, subject_id: str) -> dict[str, Any]:
        """Crypto-shred a person's data: delete their key, then rebuild every
        projection that may hold personal data."""
        if self.keystore is None:
            raise OrgError("No key store configured (master_key)")
        existed = self.keystore.erase(subject_id)
        rebuilt = []
        for name, p in self.registry.projections.items():
            if p.holds_personal_data:
                self.projections.get(name).rebuild()
                rebuilt.append(name)
        self._purge_deleted_storage(rebuilt)
        return {"subject_id": subject_id, "key_existed": existed, "rebuilt": rebuilt}

    def _purge_deleted_storage(self, projection_names: list[str]) -> None:
        """Deleted rows can survive in free pages, the SQLite WAL or PostgreSQL
        dead tuples. SQLite: secure_delete zeroes freed cells (db.py); a
        TRUNCATE checkpoint discards old page images from the WAL.
        PostgreSQL: VACUUM FULL rewrites the affected tables. (WAL archives and
        backups are governed by the retention policy: docs/deployment.md.)"""
        if self.settings.db_backend == "sqlite":
            raw = self.engine.raw_connection()
            try:
                raw.driver_connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                raw.close()
            return
        tables = [t.name for n in projection_names for t in self.registry.projections[n].metadata.sorted_tables]
        if not tables:
            return
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for t in tables:
                conn.exec_driver_sql(f'VACUUM FULL "{self.settings.pg_schema}"."{t}"')

    # -- health (D16, observability.md) ----------------------------------

    def health(self) -> dict[str, Any]:
        """``degraded`` when a follower is halted, lags more than
        ``health_lag_max`` positions for more than a minute, or when dead letters
        are waiting; ``down`` when the database cannot be read."""
        try:
            self.store.notifier.refresh()
            dead = self.followers.dead_letter_count()
            database = "ok"
        except Exception as exc:  # the database is unreachable
            return {
                "status": "down",
                "database": f"{type(exc).__name__}",
                "followers": {},
                "dead_letters": 0,
                "errors": {"database": "the org database cannot be read"},
            }
        followers = self.followers.status()
        errors: dict[str, str] = {}
        now = time.monotonic()
        for name, st in followers.items():
            if st["status"] == "halted":
                errors[name] = f"halted at position {st['position']}: {st['last_error']}"
            elif st["lag"] > self.settings.health_lag_max:
                since = self._lagging_since.setdefault(name, now)
                if now - since > 60:
                    errors[name] = f"lagging {st['lag']} positions"
                continue
            self._lagging_since.pop(name, None)
        if dead:
            errors["dead_letters"] = f"{dead} parked events: tgzr.orgs.org followers dead-letters"
        return {
            "status": "degraded" if errors else "ok",
            "database": database,
            "followers": followers,
            "dead_letters": dead,
            "errors": errors,
        }

    # -- introspection ---------------------------------------------------

    def info(self) -> dict[str, Any]:
        s = self.settings
        return {
            "org": "tgzr.orgs.org",
            "version": __version__,
            "module_api": MODULE_API_VERSION,
            "client_api": CLIENT_API_VERSION,
            "id": s.public_url or s.name,
            "organization": s.name,
            # Install sources (paths, index URLs) stay private: 'tgzr.orgs.org modules list'.
            "modules": [lm.module.info() for lm in self.registry.modules.values()],
            "auth": {
                "issuer": s.oidc_issuer,
                "audience": s.oidc_audience,
                "client_id": s.oidc_client_id,
                "scopes": list(OIDC_SCOPES),
            },
        }
