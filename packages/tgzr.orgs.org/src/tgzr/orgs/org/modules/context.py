"""Context objects handed to module code (spec: rule 2).

Modules reach the org only through these, scoped to their namespace:
loading their own aggregates, reading the public event log, their own
configuration, a read-only connection for queries, and (in reactions and
background tasks) running commands on their own aggregates.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel
from sqlalchemy import Connection
from tgzr.orgs.eventstore import EventFilter, OrgAggregate, StoredEvent, Unchanged

if TYPE_CHECKING:
    from tgzr.orgs.org.auth import Principal
    from tgzr.orgs.org.bus import CommandBus, CommandResult
    from tgzr.orgs.org.unique import UniqueValue

A = TypeVar("A")


class OwnershipError(Exception):
    """A module tried to act on an aggregate type it does not own (spec: rule 1)."""


class ModuleContext:
    def __init__(self, namespace: str, bus: CommandBus, config: dict[str, Any]):
        self.namespace = namespace
        self._bus = bus
        self.config = dict(config)
        # Set by the Org once followers exist.
        self._projections: Any = None
        self._read_engine: Any = None
        # The Org itself, for tgzr.orgs.org's built-in modules only (D46).
        self.org: Any = None

    def _own_projection(self, name: str) -> None:
        if not name.startswith(self.namespace + "."):
            raise OwnershipError(f"module {self.namespace!r} may not use projection {name!r}")

    def wait_for_projection(self, name: str, position: int, timeout: float = 10.0) -> bool:
        """Block until one of this module's projections reached ``position``."""
        self._own_projection(name)
        return self._projections.get(name).wait_for(position, timeout)

    def read_connection(self) -> Any:
        """Read-only connection (context manager) for this module's own tables."""
        return self._read_engine.connect()

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        topic = getattr(aggregate_cls, "TOPIC", "")
        if not topic.startswith(self.namespace + "."):
            raise OwnershipError(
                f"module {self.namespace!r} may not load {topic!r}; read its events or projections instead"
            )
        return self._bus.store.load(aggregate_cls, aggregate_id)

    def read_events(self, after: int = 0, limit: int = 100, filter: EventFilter | None = None) -> Sequence[StoredEvent]:
        return self._bus.store.read(after=after, limit=limit, filter=filter)

    # -- blob links (V3-D79) -------------------------------------------------------------------

    @property
    def blobs_enabled(self) -> bool:
        """Does the org store files (a blob store is set up)? Without one, uploads are refused:
        a module turns off the features that need them."""
        return self._org.blobs is not None

    @property
    def max_blob_bytes(self) -> int:
        """The largest file the org accepts (``MAX_BLOB_BYTES``): larger uploads are refused."""
        return int(self._org.settings.max_blob_bytes)

    def _own_purpose(self, purpose: str) -> None:
        if not purpose.startswith(self.namespace + "."):
            raise OwnershipError(f"module {self.namespace!r} may not use the blob purpose {purpose!r}")

    def link_blob(self, sha256: str, purpose: str, obj: str, uploader: str = "module") -> None:
        """Link a stored blob to one of this module's purposes on ``obj`` (a forwarded image)."""
        self._own_purpose(purpose)
        self._org.blob_links.link(sha256, purpose, obj, uploader)

    def blob_linked(self, sha256: str, purpose: str, obj: str) -> bool:
        """Is the blob linked to this module's ``purpose`` on ``obj`` (uploaded for it)?"""
        self._own_purpose(purpose)
        return (purpose, obj) in self._org.blob_links.links(sha256)

    def release_blob(self, sha256: str, purpose: str, obj: str) -> bool:
        """Remove a link of this module's purpose; the org deletes the blob when none is left.
        True when the blob was deleted."""
        self._own_purpose(purpose)
        return self._org.blob_links.release(sha256, purpose, obj)

    # -- people (V3-D45): read-only facts about the org's members, for every module -------------

    def member_id(self, principal: Principal) -> str | None:
        """The member a principal is (its id), or None (a service, a stranger)."""
        record = self._org.member_book.by_identity(principal.issuer, principal.subject)
        return record.id if record is not None else None

    def member_names(self, member_ids: Iterable[str]) -> dict[str, str]:
        """Display names of members (never emails); an erased member's is ``(erased)``."""
        from sqlalchemy import select
        from tgzr.orgs.org.members import org_members as m

        ids = sorted(set(member_ids))
        if not ids:
            return {}
        with self._org.read_engine.connect() as conn:
            rows = conn.execute(select(m.c.id, m.c.name).where(m.c.id.in_(ids)))
            return {r.id: r.name or "(erased)" for r in rows}

    def active_members(self, member_ids: Iterable[str]) -> set[str]:
        """Which of ``member_ids`` are active members."""
        from sqlalchemy import select
        from tgzr.orgs.org.members import org_members as m

        ids = sorted(set(member_ids))
        if not ids:
            return set()
        with self._org.read_engine.connect() as conn:
            return set(conn.execute(select(m.c.id).where(m.c.id.in_(ids), m.c.state == "active")).scalars())

    def member_actors(self, member_ids: Iterable[str]) -> dict[str, str]:
        """Who members are in every org (module API 3.1, V3-D89): their ``<issuer>|<subject>``, the
        actor of their events. A member who has not signed in yet is left out."""
        return {
            r.id: f"{r.issuer}|{r.subject}"
            for r in self._org.member_book.by_ids(member_ids)
            if r.issuer is not None and r.subject is not None
        }

    def actor_names(self, actors: Iterable[str]) -> dict[str, str]:
        """Display names of the members behind event actors (``<issuer>|<subject>``), module API
        3.1. Left out: an actor who is not a member of this org, and one whose identity
        provider gives no name (the org then keeps their email as their name)."""
        records = {a: rec for a in set(actors) if (rec := self._by_actor(a)) is not None}
        names = self.member_names(rec.id for rec in records.values())
        return {a: names[r.id] for a, r in records.items() if names.get(r.id) not in (None, r.email)}

    def actor_members(self, actors: Iterable[str]) -> dict[str, str]:
        """The member ids behind event actors (``<issuer>|<subject>``), module API 3.1: the other way
        of :meth:`member_actors`. An actor who is not a member of this org is left out."""
        return {a: rec.id for a in set(actors) if (rec := self._by_actor(a)) is not None}

    def _by_actor(self, actor: str) -> Any:
        # The issuer is a URL (no '|'); a subject may hold any character.
        issuer, sep, subject = actor.partition("|")
        return self._org.member_book.by_identity(issuer, subject) if sep else None

    def group_members(self, group: str) -> set[str]:
        """The active members of ``group`` (by name), through nested groups."""
        from tgzr.orgs.org.members import group_member_ids

        with self._org.read_engine.connect() as conn:
            return group_member_ids(conn, group)

    def member_allows(self, member_id: str, permission: str, obj: str = "org:self") -> bool:
        """May the member ``member_id`` use ``permission`` on ``obj``, as if they called (their
        relations)? False for a member who is not active. For deciding who a mention may notify
        (V3-D76)."""
        rec = next(iter(self._org.member_book.by_ids([member_id])), None)
        if rec is None or rec.state != "active" or rec.issuer is None or rec.subject is None:
            return False
        from tgzr.orgs.org.auth import Principal

        principal = Principal(issuer=rec.issuer, subject=rec.subject, app="module")
        return bool(self._org.decide(principal, permission, obj).allowed)

    def erase_subjects(self, subject_ids: Iterable[str]) -> int:
        """Crypto-shred data subjects this module owns (ids starting with ``<namespace>:`` or
        ``<namespace>-``, such as ``talky-message:<id>``) without
        rebuilding projections: the module deletes its own rows (an event its projection handles).
        For retention of module data such as messages (V3-D76). Returns how many keys existed."""
        ids = list(subject_ids)
        foreign = [s for s in ids if not s.startswith((self.namespace + ":", self.namespace + "-"))]
        if foreign:
            raise OwnershipError(f"module {self.namespace!r} may only erase its own data subjects, not {foreign[:3]}")
        keystore = self._org.keystore
        if keystore is None:
            raise OwnershipError("this org has no key store (master_key): nothing to erase")
        return sum(1 for s in ids if keystore.erase(s))

    def allows(self, principal: Principal, permission: str, obj: str = "org:self") -> bool:
        """May ``principal`` use ``permission`` on ``obj``? Roles and relation bindings (the
        same decision as the bus's; for a second permission inside a handler)."""
        return bool(self._org.decide(principal, permission, obj).allowed)

    # -- other orgs (module API 3.1, V3-D89) ---------------------------------------------------

    @property
    def org_url(self) -> str:
        """This org's public URL: how other orgs name it."""
        return self._org.links.own_url

    @property
    def issuer(self) -> str:
        """Where this org's people sign in: the start of their ``<issuer>|<subject>``. Orgs of
        different issuers cannot be linked."""
        return str(self._org.settings.oidc_issuer)

    def linked_orgs(self) -> dict[str, str]:
        """The orgs this org has an established link with: their URL and name."""
        return {r.peer_url.rstrip("/"): r.peer_name for r in self._org.link_book.all() if r.state == "established"}

    def org_modules(self, url: str | None = None) -> dict[str, str]:
        """The modules (namespace: version) of this org, or of the org at ``url`` (what its
        ``/info`` publishes, kept a minute). Raises :class:`OrgUnreachable`."""
        if url is None or url.rstrip("/") == self.org_url:
            return {ns: lm.module.version for ns, lm in self._org.registry.modules.items()}
        return self._org.peers.modules(url)

    def sign_statement(self, audience: str, claims: Mapping[str, Any]) -> str:
        """What this module states to the org at the URL ``audience`` (a receipt): a token signed
        with this org's key, which that org's module checks with :meth:`verify_statement`."""
        if not self.org_url:
            from tgzr.orgs.org.modules.api import CommandRejected

            raise CommandRejected("this org has no public URL (PUBLIC_URL): other orgs cannot check what it signs")
        return self._org.service_tokens.sign_statement(
            self.namespace, audience.rstrip("/"), claims, issuer=self.org_url
        )

    def verify_statement(self, token: str, *, org: str, module: str) -> dict[str, Any]:
        """The claims of a statement the module ``module`` of the org at the URL ``org`` signed for
        this org. Raises ``CommandRejected`` when it is not one, :class:`OrgUnreachable` when that
        org's keys cannot be read. It does not say whether ``org`` is trusted: the caller chooses
        whom it asks about."""
        return self._org.peers.verify(token, org=org, module=module)

    # -- extension points and secrets (V3-D62, V3-D63) -----------------------------------------

    def contributions(self, point: str) -> list[Any]:
        """The items other modules (and this one) contributed to this module's extension
        point ``point``, in load order; or to another module's, by its full name
        (``"status.schemes"``, module API 3.1), to call that module's helpers."""
        key = point if "." in point else f"{self.namespace}.{point}"
        found = self._org.registry.contributions.get(key)
        if found is None:
            raise KeyError(f"no extension point {key!r} (module {self.namespace!r} asked)")
        return list(found)

    def settings(self, ref: Any, entity_id: str | None, *, conn: Any = None) -> Any:
        """A settings key's effective values at ``entity_id`` (None: the org root), as the key's
        model (module API 2.4, V3-D75): the settings fold read on the org, from its projection.
        No permission is checked: module code is trusted, as with :meth:`secret`. ``conn``: a
        connection to read with (a query's ``ctx.conn``, for many calls); None: one of its own."""
        from contextlib import nullcontext

        from sqlalchemy import select
        from tgzr.orgs.contract.cascading import fold_levels
        from tgzr.orgs.org.builtin.settings import values_table as t
        from tgzr.orgs.org.levels import chain

        with nullcontext(conn) if conn is not None else self._org.read_engine.connect() as c:
            levels = chain(c, entity_id)
            rows = c.execute(select(t.c.level, t.c.data).where(t.c.key == ref.name, t.c.level.in_(levels)))
            raw = {r.level: dict(r.data) for r in rows}
        effective, _sources, _ignored = fold_levels(ref.model, [(lvl, raw[lvl]) for lvl in levels if lvl in raw])
        return effective

    def secret(self, name: str) -> str:
        """The current value of the org's secret ``name`` (the ``secrets`` builtin), for module
        code on the org (a broker): no grant is checked, modules are trusted code. Raises
        ``CommandRejected`` naming a missing secret. Never log or store the value."""
        from tgzr.orgs.org.builtin.secrets import read_value

        return read_value(self._org, name)

    def has_secret(self, name: str) -> bool:
        """Whether the org has a secret named ``name`` (to check a ``SecretRef``)."""
        from tgzr.orgs.org.builtin.secrets import find

        return find(self._org, name) is not None


class CommandCtx:
    def __init__(self, module: ModuleContext, principal: Principal, pending: Iterable[OrgAggregate] = ()):
        self.module = module
        self.principal = principal
        # What a reaction's earlier commands made, saved together with this one.
        self._pending = pending
        # The command is appended only while the log still says what the handler read.
        self._unchanged: list[Unchanged] = []

    @property
    def actor(self) -> str:
        return self.principal.actor

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        return self.module.load(aggregate_cls, aggregate_id)

    @property
    def member_id(self) -> str | None:
        """The calling member's id (None for a service): ``module.member_id(principal)``."""
        return self.module.member_id(self.principal)

    def holder_of(self, unique: UniqueValue, value: Any) -> str | None:
        """The id of the aggregate holding ``value`` (a name), or None when it is free (module API
        3.2). It stays true until the command is saved: if someone takes or frees a value
        meanwhile, nothing is saved and the handler runs again::

            if ctx.holder_of(NAMES, payload.name) is not None:
                raise CommandRejected(f"a ticket named {payload.name!r} exists")
        """
        self.module._own_projection(unique.projection)
        with self.module.read_connection() as conn:
            held, after = unique.projected(conn, value)
        holder, position = unique.followed(held, after, self.module.read_events, value, self._pending)
        self._unchanged.append(Unchanged(unique.events, position))
        return holder

    def link_blob(self, sha256: str, purpose: str, obj: str) -> None:
        """``module.link_blob`` with the caller as the uploader (V3-D79)."""
        self.module.link_blob(sha256, purpose, obj, self.principal.actor)

    def release_blob(self, sha256: str, purpose: str, obj: str) -> bool:
        """``module.release_blob`` (V3-D79)."""
        return self.module.release_blob(sha256, purpose, obj)

    def require_agreement(self, name: str) -> None:
        """Refuse this command unless the calling member agreed to the current version of the
        terms ``name`` (V3-D78): ``CommandRejected`` with the reason ``agreement_required``."""
        from tgzr.orgs.org.builtin.terms import require_agreement

        require_agreement(self, name)


class QueryCtx:
    def __init__(self, module: ModuleContext, principal: Principal, conn: Connection, access: Any = None):
        self.module = module
        self.principal = principal
        self.conn = conn  # read-only
        # The caller's access view (Org.access_view), shared with the query's permission check;
        # computed on the first visible() when the bus did not give one.
        self._access = access

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    @property
    def member_id(self) -> str | None:
        """The calling member's id (None for a service): ``module.member_id(principal)``."""
        return self.module.member_id(self.principal)

    def query(self, ref: Any, params: Any = None) -> Any:
        """Run another module's (or a builtin's) query as the caller (module API 2.3): its own
        permission checks apply, and the answer is typed by its ``QueryRef``::

            rows = ctx.query(settings_contract.effective_many, {"entity_ids": ids, "key": "acme.shot"})
        """
        org = getattr(self.module, "org", None) or getattr(self.module, "_org", None)
        if org is None:
            raise RuntimeError("ctx.query needs a running org")
        return org.queries.run(self.principal, ref.namespace, ref.query_name, params if params is not None else {})

    def visible(self, col: Any, permission: str, object_type: str = "entity") -> Any:
        """A WHERE clause keeping the rows whose ``col`` (object ids without the
        ``<type>:`` prefix) names an object the caller may use ``permission`` on.

        True for a system principal holding the permission; otherwise one indexed
        probe of the closure index per row (an org admin sees every row).
        """
        from sqlalchemy import false, true

        org = getattr(self.module, "org", None) or getattr(self.module, "_org", None)
        if self.principal.kind == "system":
            return true() if self.principal.allows(permission) else false()
        if org is None:
            return false()
        if self._access is None:
            self._access = org.access_view(self.conn, self.principal)
        view = self._access
        return org.access_index.visible_filter(
            col, object_type, permission, view.subject_sets, view.bindings, admin=view.admin
        )


class OrgStopped(RuntimeError):
    """A background task still ran after the org had stopped: it may not use the org any more."""


class BackgroundGate:
    """Open while the org is up. Once :meth:`close` returns, no command of the task is running and
    none can start, even from a task that did not stop."""

    def __init__(self) -> None:
        self._lock = threading.Condition()
        self._closed = False
        self._inside = 0

    def check(self) -> None:
        if self._closed:
            raise OrgStopped("the org has stopped: a background task must return when ctx.stopping is set")

    def __enter__(self) -> None:
        with self._lock:
            self.check()
            self._inside += 1

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            self._inside -= 1
            self._lock.notify_all()

    def close(self, timeout: float) -> bool:
        """Refuse new commands and wait for those that run; False when one still runs."""
        with self._lock:
            self._closed = True
            return self._lock.wait_for(lambda: self._inside == 0, timeout)


class BackgroundCtx:
    """What a background task gets (module API 3.2, ``@module.background()``)."""

    def __init__(self, module: ModuleContext, principal: Principal, stopping: threading.Event, gate: BackgroundGate):
        self._module = module
        self._gate = gate
        self.principal = principal
        #: Set when the org stops: wait on it instead of sleeping, and return.
        self.stopping = stopping

    @property
    def module(self) -> ModuleContext:
        """The module's own context; ``OrgStopped`` once the org has stopped."""
        self._gate.check()
        return self._module

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        return self.module.load(aggregate_cls, aggregate_id)

    def command(
        self, ref: Any, payload: Any = None, aggregate_id: str | None = None, *, idempotency_key: str | None = None
    ) -> CommandResult:
        """Run one of this module's commands, as the module itself, and save it at once. Several org
        processes each run the task: give what comes from outside an ``idempotency_key`` made
        from its own id, or let the command ignore what it already has. ``OrgStopped`` once the org
        has stopped."""
        with self._gate:
            return self._module._bus.execute(
                self.principal,
                ref.stream_type,
                ref.command_name,
                payload if payload is not None else {},
                aggregate_id,
                issuer_module=self._module.namespace,
                idempotency_key=idempotency_key,
            )


class ReactionCtx:
    """Commands dispatched here are saved together with the reaction's
    position, in one transaction, after the handler returns."""

    def __init__(self, module: ModuleContext, principal: Principal, event: StoredEvent):
        self.module = module
        self.principal = principal
        self.event = event
        self._pending: list[Any] = []
        self._unchanged: list[Unchanged] = []  # what the commands were decided from

    @property
    def config(self) -> dict[str, Any]:
        return self.module.config

    def load(self, aggregate_cls: type[A], aggregate_id: str) -> A:
        return self.module.load(aggregate_cls, aggregate_id)

    def dispatch(
        self,
        aggregate_type: str,
        command: str,
        payload: BaseModel | dict[str, Any] | None = None,
        aggregate_id: str | None = None,
    ) -> str:
        """Run one of this module's commands. Returns the aggregate id."""
        res = self.module._bus.execute(
            self.principal,
            aggregate_type,
            command,
            payload or {},
            aggregate_id,
            issuer_module=self.module.namespace,
            buffer=self._pending,
            unchanged=self._unchanged,
        )
        return res.aggregate_id

    def dispatch_entity(self, ref: Any, payload: Any = None, entity_id: str | None = None) -> str:
        """Run a command of the ``entities`` builtin on an entity of one of this module's own
        types (``Module(entity_types=...)``), module API 3.1: saved with the reaction's position,
        like :meth:`dispatch`. Returns the entity's id::

            wish = ctx.dispatch_entity(entities.create_entity, {"type": "wish", "code": code, ...})
        """
        from dataclasses import replace

        if ref.namespace != "entities" or ref.stream_type != "entities.Entity":
            raise OwnershipError(f"dispatch_entity runs commands of entities.Entity, not {ref.name}")
        org = self.module._org
        own = {t.name for t in org.registry.modules[self.module.namespace].module.entity_types}
        if entity_id is None:
            data = payload if isinstance(payload, BaseModel) else ref.payload_model.model_validate(payload or {})
            type_name, payload = getattr(data, "type", ""), data
        else:
            from tgzr.orgs.org.builtin.entities import Entity

            type_name = self.module._bus.store.load(Entity, entity_id).type
        if type_name not in own:
            raise OwnershipError(f"module {self.module.namespace!r} does not declare the entity type {type_name!r}")
        res = self.module._bus.execute(
            replace(self.principal, permissions=frozenset({"entities:write"})),
            ref.stream_type,
            ref.command_name,
            payload or {},
            entity_id,
            buffer=self._pending,
            unchanged=self._unchanged,
        )
        return res.aggregate_id
