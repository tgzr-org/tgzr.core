"""The org: wires the event store, modules, buses, followers and auth."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packaging.version import Version
from sqlalchemy import Column, DateTime, MetaData, String, Table, delete, insert, select, update
from tgzr.orgs.eventstore import EventFilter, EventStore, FollowerScheduler, SqlKeyStore
from tgzr.orgs.eventstore.schema import followers
from tgzr.orgs.org import CLIENT_API_VERSION, MODULE_API_VERSION, __version__, migrations
from tgzr.orgs.org.access import (
    BUILTIN_MODEL,
    AccessIndex,
    AuthorizationModel,
    Bindings,
    Decision,
    ObjectTypeDef,
    RelationDef,
    parse_object,
    principal_subjects,
)
from tgzr.orgs.org.auth import AUTHENTICATED, Authenticator, Forbidden, Principal, system_principal
from tgzr.orgs.org.background import BackgroundTasks
from tgzr.orgs.org.blobs import BlobStoreUnavailable, LocalBlobStore
from tgzr.orgs.org.builtin import BUILTIN_MODULES
from tgzr.orgs.org.builtin.edge_requirements import EdgeRequirementsService
from tgzr.orgs.org.bus import CommandBus, PageBus, QueryBus
from tgzr.orgs.org.db import make_engine
from tgzr.orgs.org.members import MEMBERS_ACTOR, MEMBERS_PROJECTION, PERM_MEMBERS_ADMIN, MemberBook, Membership
from tgzr.orgs.org.modules.api import Module
from tgzr.orgs.org.modules.loader import ModuleRegistry, build_registry
from tgzr.orgs.org.peers import PeerFacts
from tgzr.orgs.org.projections import ModuleProjectionFollower, ProjectionManager
from tgzr.orgs.org.reactions import ReactionFollower, ReactionManager
from tgzr.orgs.org.settings import OIDC_SCOPES, OrgSettings

log = logging.getLogger(__name__)

_core_md = MetaData()
installed_modules = Table(
    "installed_modules",
    _core_md,
    Column("namespace", String(64), primary_key=True),
    Column("version", String(64), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


TREE_PROJECTION = "entities.tree"  # keeps the access closure index (V3-D17)


# The subjects a module's org relation takes (V3-D84): no "*", no includes or inheritance.
ORG_RELATION_SUBJECTS = ["user", "service", "link", "userset"]


def access_model_of(registry: ModuleRegistry) -> AuthorizationModel:
    """The built-in access model with the object types the loaded modules declare
    (``Module.access_types``, V3-D63), named ``<namespace>:<type>``, and their org
    relations (``Module.org_relations``, V3-D84), named ``<namespace>:<name>`` on ``org``."""
    model = BUILTIN_MODEL
    for ns, lm in registry.modules.items():
        declared = lm.module.access_types
        types = {
            f"{ns}:{t}": ObjectTypeDef(relations={r: RelationDef(types=list(kinds)) for r, kinds in rels.items()})
            for t, rels in declared.items()
        }
        rels = {
            "org": {ref.relation: RelationDef(types=list(ORG_RELATION_SUBJECTS)) for ref in lm.module.org_relations}
        }
        if types or rels["org"]:
            model = model.extend(ns, types=types, relations=rels if rels["org"] else None)
    return model


@dataclass(frozen=True)
class AccessView:
    """One request's view of the caller's access (:meth:`Org.access_view`)."""

    subject_sets: frozenset[str]
    admin: bool
    bindings: Bindings


class OrgError(Exception):
    pass


def _s3_blob_store(settings: OrgSettings) -> Any:
    """The S3 blob store (V3-D47), checked: the org refuses to start without the extra, its
    settings or a reachable bucket."""
    try:
        from tgzr.orgs.org.blobs_s3 import S3BlobStore
    except ImportError as e:
        raise OrgError(f"BLOB_STORE=s3 needs the S3 extra: install tgzr.orgs.org[s3] ({e})") from e
    secret = settings.blob_s3_secret_access_key
    missing = [
        name
        for name, value in (
            ("BLOB_S3_BUCKET", settings.blob_s3_bucket),
            ("BLOB_S3_ACCESS_KEY_ID", settings.blob_s3_access_key_id),
            ("secrets/blob_s3_secret_access_key", secret.get_secret_value() if secret else ""),
        )
        if not value
    ]
    if missing:
        raise OrgError(f"BLOB_STORE=s3 needs {', '.join(missing)}")
    store = S3BlobStore(
        bucket=settings.blob_s3_bucket,
        access_key_id=settings.blob_s3_access_key_id,
        secret_access_key=secret.get_secret_value() if secret else "",
        max_bytes=settings.max_blob_bytes,
        tmp_root=settings.blob_dir,
        endpoint_url=settings.blob_s3_endpoint_url,
        region=settings.blob_s3_region,
        key_prefix=settings.blob_s3_key_prefix,
    )
    try:
        store.check()
    except BlobStoreUnavailable as e:
        raise OrgError(f"BLOB_STORE=s3: {e}") from e
    return store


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
        self.background = BackgroundTasks(self.commands, self.registry.background_tasks)  # module API 3.2
        for ns in self.registry.modules:
            mctx = self.commands.module_context(ns)
            mctx._projections = self.projections
            mctx._read_engine = self.read_engine
            mctx._org = self  # QueryCtx.visible reads the access index through it
        for builtin in BUILTIN_MODULES:
            self.commands.module_context(builtin.namespace).org = self
        self.edge_requirements = EdgeRequirementsService(settings, self.registry)
        # Org membership (D52), reloaded as soon as the members projection moves.
        self.member_book = MemberBook(self.read_engine)
        self.projections.get(MEMBERS_PROJECTION).on_advance.append(self.member_book.refresh)
        self.members = Membership(
            self.member_book,
            self.commands,
            refresh_every=settings.member_profile_refresh_seconds,
            access_settled=lambda position: self.followers.wait_for(
                TREE_PROJECTION, position, self.settings.read_your_writes_timeout
            ),
        )
        # Service principals (V3-D12), reloaded as soon as their projection moves.
        from tgzr.orgs.org.builtin.services import SERVICES_PROJECTION, ServiceBook

        self.service_book = ServiceBook(self.read_engine)
        self.projections.get(SERVICES_PROJECTION).on_advance.append(self.service_book.refresh)
        # Links between orgs (cross-org.md): linked orgs' principals.
        from tgzr.orgs.org.builtin.links import LINKS_PROJECTION, LinkBook, LinkService

        self.link_book = LinkBook(self.read_engine)
        self.projections.get(LINKS_PROJECTION).on_advance.append(self.link_book.refresh)
        self.links = LinkService(self)
        self.peers = PeerFacts(self)  # what modules read from other orgs (V3-D89)
        # Set when the server is asked to stop (serve): long-lived responses (event streams)
        # end by themselves, so the stop does not wait for them.
        self.stopping = threading.Event()
        # The live channel (V3-D77): typing, presence; never stored.
        from tgzr.orgs.org.live import LiveHub

        self.live = LiveHub(f"{settings.name}:{settings.pg_schema}", self.engine)
        from tgzr.orgs.org.service_tokens import ServiceTokens, load_or_create_key

        signing = settings.service_signing_key.get_secret_value() if settings.service_signing_key else None
        self.service_tokens = ServiceTokens(
            load_or_create_key(signing, Path(settings.project_dir) / "secrets" / "service_signing_key"),
            issuer=(settings.public_url or f"tgzr-org:{settings.name}").rstrip("/"),
            ttl_minutes=settings.service_token_minutes,
        )
        self.authenticator = Authenticator(
            settings,
            jwks_fetch=jwks_fetch,
            userinfo_fetch=userinfo_fetch,
            services=self.service_book,
            members=self.members,
            linked_org=self.links.principal,
        )
        self.authenticator.service_tokens = self.service_tokens
        self.authenticator.service_claim_check = self._check_supervised
        # Relation-based access (V3-D16/17): the closure index is kept by the
        # entities tree projection; the buses ask decide() (see there).
        from tgzr.orgs.org.builtin.entities import ancestors as entities_ancestors

        self.access_model = access_model_of(self.registry)
        # The closure follower (kept by the entities tree projection) reads the same model.
        self.registry.projections[TREE_PROJECTION].access.model = self.access_model
        self.access_index = AccessIndex(self.access_model, ancestors=entities_ancestors)
        # Per permission and object type: a module may bind another module's permission on its
        # own object types (access:admin on storage:storage), so the maps merge.
        self.declared_bindings: dict[str, dict[str, Any]] = {}
        for lm in self.registry.modules.values():
            for perm, by_type in lm.module.permissions.items():
                self.declared_bindings.setdefault(perm, {}).update(by_type)
        Bindings(self.declared_bindings).validate(self.access_model)
        self._bindings: tuple[int, Bindings] | None = None
        self.commands.access_check = self._access_check
        self.pages.access_check = self._access_check
        self.queries.access = self
        self.blobs = None
        if settings.blob_store == "local":
            self.blobs = LocalBlobStore(settings.blob_dir, settings.max_blob_bytes)
        elif settings.blob_store == "s3":
            self.blobs = _s3_blob_store(settings)
        # Blob links (V3-D79): which purpose and object each blob serves.
        from tgzr.orgs.org.blob_links import BlobLinks

        self.blob_links = BlobLinks(self.engine, self.read_engine, self.blobs)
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

    def check_log_format(self) -> None:
        """Refuse a log written before 0.400 (V3-D85: no org is carried over): a log that is
        not empty must begin with ``org.Log.Started``. A database without a log yet passes."""
        from sqlalchemy import inspect as sa_inspect
        from tgzr.orgs.contract.builtins.org import LOG_FORMAT, LOG_STARTED

        refused = (
            "This org's log was written before tgzr 0.400 and cannot be used: 0.400 carries no org "
            "over. Create a new org ('tgzr.orgs.org init' in a new folder, then 'migrate') and set it "
            "up again."
        )
        if not sa_inspect(self.engine).has_table("events"):
            return  # a new database
        try:
            first = self.store.read(after=0, limit=1)
        except Exception as e:  # an event this version cannot read: fail closed
            raise OrgError(f"{refused} (its first event cannot be read: {str(e) or type(e).__name__})") from e
        if not first:
            return
        ev = first[0]
        if ev.event_type != LOG_STARTED or int(ev.data.get("format", 0)) != LOG_FORMAT:
            raise OrgError(refused)

    def _start_log(self) -> None:
        from tgzr.orgs.contract.builtins.org import LOG_FORMAT

        self.commands.execute(
            system_principal("org", ("org:log:start",)),
            "org.Log",
            "start",
            {"format": LOG_FORMAT, "version": __version__},
        )

    def migrate(self) -> list[str]:
        """Bring core and every loaded module up to date. A module whose
        version changed runs its migrations, then rebuilds the projections it
        marks in ``rebuild_on_upgrade``. Downgrades are refused (restore a
        backup instead). Returns human-readable actions."""
        actions: list[str] = []
        self.check_log_format()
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
        if self.store.max_position() == 0:
            self._start_log()
            actions.append("started the log (format 1)")
        return actions

    def drop_module(self, namespace: str, migrations_dir: Any = None) -> None:
        """Uninstall support: drop the module's projections (never its events)."""
        if migrations_dir:
            migrations.downgrade_to_base(self.engine, namespace, migrations_dir)
        with self.engine.begin() as conn:
            conn.execute(delete(followers).where(followers.c.name.like(f"{namespace}.%")))
            conn.execute(delete(installed_modules).where(installed_modules.c.namespace == namespace))

    # -- lifecycle -----------------------------------------------------

    def start(self) -> None:
        self.check_log_format()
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
        self.seed_entity_types()
        self.seed_access()
        self.followers.start()
        self._started = True
        self.links.start()
        self.live.start()
        self.background.start()

    def seed_entity_types(self) -> list[str]:
        """Define the template's entity types while the org has none (V3-D36)."""
        from tgzr.orgs.org.builtin.entities import seed_template

        defined = seed_template(self, self.settings.entity_template)
        defined += self._seed_module_types()
        if defined:
            log.info(
                "entity types from the %r template and the modules: %s",
                self.settings.entity_template,
                ", ".join(defined),
            )
        return defined

    def _seed_module_types(self) -> list[str]:
        """The entity types the modules declare (V3-D89), each unless its name was ever defined:
        an admin's changes, and a type they removed, are kept."""
        from tgzr.orgs.eventstore import EventFilter
        from tgzr.orgs.org.builtin.entities import type_id

        defined = []
        for lm in self.registry.modules.values():
            for spec in lm.module.entity_types:
                if self.store.read(after=0, limit=1, filter=EventFilter.of(stream_ids=[type_id(spec.name)])):
                    continue
                self.commands.execute(system_principal("entities"), "entities.EntityType", "define", spec)
                defined.append(spec.name)
        return defined

    def seed_access(self) -> list[str]:
        """Write each tuple of ``TGZR_ORG_ACCESS_SEED`` once (V3-D84). A tuple whose stream
        ever existed is skipped, even after a revoke. A tuple naming a relation the access
        model lacks (its module is not installed) waits, logged, for a later start.
        Returns the tuples written."""
        from tgzr.orgs.eventstore import EventFilter
        from tgzr.orgs.org.access.tuples import TupleSyntaxError, parse_tuple

        written = []
        for text in self.settings.access_seed:
            try:
                t = parse_tuple(text.strip())
            except TupleSyntaxError as e:
                raise OrgError(f"TGZR_ORG_ACCESS_SEED: {e}") from None
            type_name = t.object.type
            if type_name not in self.access_model.types or t.relation not in self.access_model.relations_of(type_name):
                log.info("access seed: %s waits: the access model has no %s#%s yet", t, type_name, t.relation)
                continue
            if self.store.read(after=0, limit=1, filter=EventFilter.of(stream_ids=[t.stream_id])):
                continue
            self.commands.execute(system_principal("access-seed"), "access.Tuple", "grant", t.data())
            log.info("access seed: wrote %s", t)
            written.append(str(t))
        return written

    # -- access ----------------------------------------------------------

    def access_position(self, conn: Any) -> int:
        """The position access caches are keyed by: the closure follower's, known without a
        query while it runs in this process; the closure's last access event in the
        database otherwise (CLI, tests, a halted or rebuilding follower)."""
        known = self.followers.known_position(TREE_PROJECTION)
        return known if known is not None else self.access_index.position(conn)

    def bindings(self, conn: Any, position: int | None = None) -> Bindings:
        """The permission bindings in force (declared, with admin overrides), cached per closure position."""
        pos = self.access_position(conn) if position is None else position
        cached = self._bindings
        if cached is None or cached[0] != pos:
            cached = self._bindings = (pos, self.access_index.bindings(conn, self.declared_bindings))
        return cached[1]

    def access_view(self, conn: Any, principal: Principal) -> AccessView | None:
        """What a request's checks need, computed once (one position, cached per position):
        the principal's subject sets, whether it is an org admin, the bindings. ``None``
        for a system principal (its fixed permissions decide)."""
        if principal.kind == "system":
            return None
        pos = self.access_position(conn)
        sets, admin = self.access_index.principal_access(conn, self.subjects_of(principal), pos)
        return AccessView(sets, bool(admin), self.bindings(conn, pos))

    def _check_supervised(self, claims: dict[str, Any]) -> None:
        """A supervised reactor's service token (V3-D55): its reactor is still declared and,
        on a host, the host (its id) is still enrolled; otherwise AuthError."""
        from sqlalchemy import select
        from tgzr.orgs.org.auth import AuthError
        from tgzr.orgs.org.builtin.hosts import host_is_enrolled
        from tgzr.orgs.org.builtin.reactors import org_reactors

        reactor, host = str(claims.get("reactor") or ""), str(claims.get("host") or "")
        if reactor:
            with self.read_engine.connect() as conn:
                row = conn.execute(
                    select(org_reactors.c.state).where(
                        org_reactors.c.name == reactor, org_reactors.c.state == "declared"
                    )
                ).first()
            if row is None:
                raise AuthError(f"reactor {reactor!r} is no longer declared: its tokens are refused")
        if host and host != "org" and not host_is_enrolled(self, host):
            raise AuthError("the host this token was made for was removed: its tokens are refused")

    def subjects_of(self, principal: Principal) -> list[str]:
        """The principal's own access subjects (see :func:`principal_subjects`)."""
        if principal.kind == "service":
            return principal_subjects(service_id=principal.subject)
        if principal.kind == "link":
            return principal_subjects(link_id=principal.link_id)
        if principal.kind == "user":
            return principal_subjects(issuer=principal.issuer, subject=principal.subject, member=True)
        return []

    def subject_sets(self, conn: Any, principal: Principal) -> frozenset[str]:
        return self.access_index.subject_sets(conn, self.subjects_of(principal), self.access_position(conn))

    def access_summary(self, principal: Principal) -> dict[str, list[str]]:
        """The principal's groups, relations on ``org:self`` and the permissions those
        relations grant on ``org:self`` (``GET /me``, V3-D84). An admin holds ``*``."""
        from sqlalchemy import select
        from tgzr.orgs.org.access.closure import access_closure as c

        with self.read_engine.connect() as conn:
            sets = self.subject_sets(conn, principal)
            rels = (
                conn.execute(
                    select(c.c.relation)
                    .where(c.c.object_type == "org", c.c.object_id == "self", c.c.subject_set.in_(sorted(sets)))
                    .distinct()
                )
                .scalars()
                .all()
                if sets
                else []
            )
            bindings = self.bindings(conn)
        groups = sorted({s.split("#", 1)[0].removeprefix("group:") for s in sets if s.startswith("group:")})
        if principal.kind == "system":
            perms = sorted(principal.permissions)
        elif "admin" in rels:
            perms = ["*"]
        else:
            held = set(rels)
            perms = sorted(p for p in bindings.permissions() if held & set(bindings.relations_for(p, "org")))
        return {"groups": groups, "relations": sorted(rels), "permissions": perms}

    def decide(
        self,
        principal: Principal,
        permission: str,
        obj: str = "org:self",
        conn: Any = None,
        view: AccessView | None = None,
    ) -> Decision:
        """May ``principal`` use ``permission`` on ``obj``?

        The relations on the object decide (the closure index, with the permission's
        bindings; ``org:self#admin`` grants everything), V3-D84. System principals have
        only their fixed permissions.
        """
        if permission == AUTHENTICATED:
            return Decision(True, "authenticated")
        if principal.kind == "system":
            if principal.allows(permission):
                return Decision(True, f"{permission}: a permission of system principal {principal.subject}")
            return Decision(False, f"{permission} is not among this system principal's permissions")
        try:
            parse_object(obj)
        except ValueError:
            return Decision(False, f"{permission} is needed on {obj}")
        if conn is None:
            with self.read_engine.connect() as c:
                return self.decide(principal, permission, obj, c, view)
        if view is None:
            view = self.access_view(conn, principal)
            assert view is not None  # not a system principal
        return self.access_index.check_sets(conn, view.subject_sets, permission, obj, view.bindings)

    def allows(self, principal: Principal, permission: str, obj: str = "org:self") -> bool:
        """``decide(...).allowed``: the UIs' and routes' check."""
        return bool(self.decide(principal, permission, obj).allowed)

    def require(
        self,
        principal: Principal,
        permission: str,
        obj: str = "org:self",
        conn: Any = None,
        view: AccessView | None = None,
    ) -> None:
        """Raise :class:`Forbidden` naming the permission and the object unless ``decide`` allows it."""
        self._access_check(principal, permission, obj, conn, view)

    def _access_check(
        self, principal: Principal, permission: str, obj: str, conn: Any = None, view: AccessView | None = None
    ) -> None:
        decision = self.decide(principal, permission, obj, conn, view)
        if not decision.allowed and principal.kind != "system":
            # Read-your-writes for access (V3-D84): an entity the caller just created, or a
            # grant just made, may not be in the closure index yet. Before refusing, wait
            # (up to the read-your-writes timeout) until the index has seen the log as this
            # process knows it, then decide once more. Only refusals pay for it.
            head = self.store.notifier.known
            if self.followers.wait_for(TREE_PROJECTION, head, self.settings.read_your_writes_timeout):
                decision = self.decide(principal, permission, obj)
        if not decision.allowed:
            err = Forbidden(permission, obj)
            err.reason = decision.reason  # type: ignore[attr-defined]
            raise err

    def has_members(self) -> bool:
        """Whether anyone was ever invited (read from the log, not the projection)."""
        flt = EventFilter(event_types=frozenset({"org.Member.Invited"}))
        return bool(self.store.read(after=0, limit=1, filter=flt))

    def bootstrap_admin(self) -> str | None:
        """Invite ``admin_email`` into the group ``admins`` when the org has no members
        (D52, V3-D84; the default seed makes ``admins`` org admins). Returns the new
        member's id, or None."""
        email = (self.settings.admin_email or "").strip()
        if not email or self.has_members():
            return None
        who = system_principal(MEMBERS_ACTOR, (PERM_MEMBERS_ADMIN, "*"))
        res = self.commands.execute(who, "org.Member", "invite", {"email": email, "groups": ["admins"]})
        log.info("invited the bootstrap admin %s (TGZR_ORG_ADMIN_EMAIL)", email.lower())
        return res.aggregate_id

    def stop(self) -> None:
        if self._started:
            self.background.stop()  # first: a task may still be writing
            self.live.stop()
            self.links.stop()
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
        # Recorded, so that bridges forward the erasure to orgs holding a copy.
        self.commands.execute(
            system_principal("erasure", ("org:subjects:erase",)),
            "org.Subject",
            "record_erased",
            {"subject_id": subject_id},
        )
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
        are waiting, or when a module's background task keeps failing; ``down`` when the
        database cannot be read."""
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
                "background": self.background.status(),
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
        background = self.background.status()
        for name, st in background.items():
            if st["attempts"]:
                errors[f"background:{name}"] = (
                    f"failed {st['attempts']} times in a row ({st['last_error']}): see the log"
                )
        if dead:
            errors["dead_letters"] = f"{dead} parked events: tgzr.orgs.org followers dead-letters"
        return {
            "status": "degraded" if errors else "ok",
            "database": database,
            "followers": followers,
            "dead_letters": dead,
            "background": background,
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
            # The address this org links with (V3-D90): the only one other orgs may use for it.
            "links": {"url": self.links.own_url or None},
        }
