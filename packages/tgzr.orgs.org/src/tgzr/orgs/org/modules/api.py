"""What a module declares (spec: Module system).

A module package exposes one :class:`Module` object through the entry point
group ``tgzr.orgs.modules``::

    [project.entry-points."tgzr.orgs.modules"]
    tasks = "tgzr.orgs.modules.tasks:module"

Everything a module defines is namespaced by ``Module.namespace``:

* aggregate TOPICs ``<ns>.<Aggregate>``, event TOPICs ``<ns>.<Aggregate>.<Event>``
* permissions ``<ns>:<action>``
* projection names ``<ns>.<name>`` and table names ``<ns>_<name>``

Module API 2 (V3-D30): commands and queries are bound to the typed handles of
the module's **contract** (``contract.py``, importable without the org: V3-D10),
so names and models cannot drift between the server and its clients::

    @module.command(contract.create_task, aggregate=Task, permission="tasks:write")
    def create(ctx: CommandCtx, payload: CreateTask) -> Task: ...

    @module.query(contract.board, permission="tasks:read")
    def board(ctx: QueryCtx, params: BoardParams) -> list[TaskRow]: ...

``on=`` names the object the permission is checked on: a string, or a
callable ``(ctx, payload, aggregate_id | None) -> str``; default ``org:self``
(entities come in M3). The V1 form ``command(Task, "create", ...)`` is still
accepted.

Handler signatures::

    @module.command(Task, "create", permission="tasks:write", creates=True)
    def create(ctx: CommandCtx, payload: CreateTask) -> Task: ...

    @module.command(Task, "rename", permission="tasks:write")
    def rename(ctx: CommandCtx, task: Task, payload: RenameTask) -> None: ...

    @module.query("open", permission="tasks:read")
    def open_tasks(ctx: QueryCtx, params: OpenParams) -> list[TaskRow]: ...

    @module.reaction("directory.Person.Archived")
    def on_archived(ctx: ReactionCtx, event: StoredEvent) -> None: ...

    @module.page("admin", permission="tasks:admin")
    def admin_page(ctx: QueryCtx) -> dict: ...  # a remote_ui document (RemoteUI().dump())

Extension points (V3-D63): a module accepts items of a class from other modules, which
contribute them (its own namespace or one they require)::

    storage = Module(namespace="storage", ..., extension_points={"types": StorageTypeProvider})
    s3 = Module(namespace="storage_s3", ..., requires=("storage",), contributes={"storage.types": [S3]})

    providers = ctx.module.contributions("types")  # in the storage module's handlers

Object types (V3-D63): ``access_types={"storage": {"user": ["user", "service", "link",
"userset"]}}`` adds the type ``storage:storage`` (relation -> subject kinds) to the org's
access model; its objects are ``storage:storage:<id>``, granted with ``access.grant``.
"""

from __future__ import annotations

import re
import typing
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version
from pydantic import BaseModel, TypeAdapter
from tgzr.libs.package_management.resolve import Target
from tgzr.orgs.contract import CommandRef, NoPayload, OrgRelationRef, QueryRef
from tgzr.orgs.contract.builtins.entities import DefineEntityType
from tgzr.orgs.contract.builtins.org import Attention
from tgzr.orgs.eventstore import OrgAggregate, event_types
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.blob_links import BlobPurpose
from tgzr.orgs.org.live import LiveTopic
from tgzr.orgs.org.projections import Projection

NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")  # an extension point, an object type, a relation


class ModuleDefinitionError(Exception):
    pass


@dataclass(frozen=True)
class EdgeInfo:
    """Who asks for home plugins (D48), passed to ``Module.edge_requirements``.

    ``client`` is the edge's distribution at its exact version
    (``tgzr.edge.nice_client==1.2.3``); ``target`` its Python version and platform
    (``target.marker_environment()`` for PEP 508 markers); ``groups`` the
    caller's groups (direct and nested) and ``relations`` their relations on
    ``org:self`` (built-in and module ones, V3-D84).
    """

    client: Requirement
    target: Target
    groups: frozenset[str] = frozenset()
    relations: frozenset[str] = frozenset()

    @property
    def client_name(self) -> str:
        return self.client.name

    @property
    def client_version(self) -> Version:
        (spec,) = self.client.specifier
        return Version(spec.version)


class CommandRejected(Exception):
    """Raised by a command handler when domain rules refuse the command (HTTP 400).

    ``reason`` (module API 2.3): a stable, machine-readable name for the refusal
    (``entity_type_not_accepted``), sent as the problem's ``reason`` member so clients can
    raise their own exception for it; the message stays for people."""

    def __init__(self, message: str = "", *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class AggregateSpec:
    cls: type[OrgAggregate]
    type: str
    module: str
    read_permission: str


@dataclass(frozen=True)
class CommandSpec:
    aggregate_type: str
    name: str
    module: str
    handler: Callable[..., Any]
    payload_model: type[BaseModel]
    permission: str
    creates: bool
    description: str
    # The object the permission is checked on (str, or callable(ctx, payload, aggregate_id)).
    on: Any = "org:self"
    ref: CommandRef[Any] | None = None
    # Entity extension (V3-D15): the entity type this aggregate extends; a missing
    # stream is started on an existing entity of that type ("*": any type).
    extends: str | None = None

    @property
    def command(self) -> str:
        """The envelope's command name: ``<stream type>.<name>``."""
        return f"{self.aggregate_type}.{self.name}"

    @property
    def path(self) -> str:
        """Every command goes through ``POST /commands`` (V3-D9)."""
        return "/commands"


@dataclass(frozen=True)
class QuerySpec:
    module: str
    name: str
    handler: Callable[..., Any]
    params_model: type[BaseModel]
    permission: str
    projections: tuple[str, ...]
    response_type: Any
    description: str
    on: Any = "org:self"
    ref: QueryRef[Any, Any] | None = None

    @property
    def query(self) -> str:
        return f"{self.module}.{self.name}"

    @property
    def path(self) -> str:
        return f"/queries/{self.module}/{self.name}"

    def validate_result(self, result: Any) -> Any:
        """The handler's result checked against the declared result model (api.md)."""
        if self.response_type is Any or self.response_type is None:
            return result
        return TypeAdapter(self.response_type).validate_python(result, from_attributes=True)


@dataclass(frozen=True)
class PageSpec:
    """A UI page: GET returns a ``tgzr.libs.nice.tools.remote_ui`` document
    that clients (admin UI, desktop) render; its actions call the module's
    command and query routes with the user's own token."""

    module: str
    name: str
    handler: Callable[..., Any]
    permission: str
    projections: tuple[str, ...]
    description: str

    @property
    def path(self) -> str:
        return f"/pages/{self.module}/{self.name}"


@dataclass(frozen=True)
class ReactionSpec:
    module: str
    name: str
    event_types: frozenset[str]
    handler: Callable[..., Any]

    @property
    def follower_name(self) -> str:
        return f"reaction:{self.module}.{self.name}"


@dataclass(frozen=True)
class BackgroundSpec:
    module: str
    name: str
    handler: Callable[..., Any]

    @property
    def full_name(self) -> str:
        return f"{self.module}.{self.name}"


SETTINGS_LEVELS = ("all", "top_level", "org")


@dataclass(frozen=True)
class StatusCheck:
    """A check of entity statuses (module API 2.4, V3-D75), contributed to the ``entities``
    builtin's extension point ``entities.status_checks``. ``namespace`` is the contributing
    module's: ``check(ctx, entity_type, at, status)`` runs with its context, ``at`` being the
    entity, or its parent when it is being created (None: the org root). It raises
    ``CommandRejected`` to refuse the status. Called on ``create`` and ``change_status`` only."""

    namespace: str
    check: Callable[[Any, str, str | None, str], None]


@dataclass(frozen=True)
class SettingsKey:
    """A settings key a module declares (V3-D49, settings.md): ``ref`` names it and
    carries its model (from the module's contract); ``read`` and ``write`` may name
    permissions of the module's namespace instead of ``settings:read`` / ``settings:write``.

    ``levels`` (module API 2.2): ``"all"``, or ``"top_level"`` to allow values on the org root
    and top-level entities only (its direct children, whatever their type), or ``"org"`` (module
    API 3.1) for a value of the whole org, on the org root only. ``check(ctx, values)`` (module API 2.2) gets the declaring
    module's context and the values a level holds after a ``set`` or an ``unset`` (when any
    remain), and raises ``CommandRejected`` to refuse them: what the model alone cannot say
    (a name that must be installed, fields that go together)."""

    ref: Any  # tgzr.orgs.contract.SettingsKeyRef
    title: str
    description: str = ""
    read: str | None = None
    write: str | None = None
    levels: str = "all"
    check: Callable[[Any, Mapping[str, Any]], None] | None = None

    @property
    def name(self) -> str:
        return str(self.ref.name)

    @property
    def model(self) -> type[BaseModel]:
        return self.ref.model


def check_settings_model(name: str, model: type[BaseModel]) -> None:
    """A key's model: every field has a default, no extra fields, a JSON Schema."""
    for field_name, info in model.model_fields.items():
        if info.is_required():
            raise ModuleDefinitionError(
                f"settings key {name}: field {field_name} has no default (every field needs one)"
            )
    if model.model_config.get("extra") == "allow":
        raise ModuleDefinitionError(f"settings key {name}: the model must not allow extra fields")
    try:
        model.model_json_schema()
    except Exception as e:  # noqa: BLE001 - a field type pydantic cannot describe
        raise ModuleDefinitionError(f"settings key {name}: no JSON Schema for the model ({e})") from e


@dataclass
class Module:
    namespace: str
    version: str
    publisher: str
    org_api: str = ">=3,<4"
    description: str = ""
    # Directory of Alembic revision files for this module's projection tables.
    migrations: Path | str | None = None
    # Projections to rebuild when upgrading TO this version.
    rebuild_on_upgrade: Iterable[str] = ()
    # Namespaces of modules this one builds on (their packages are normal
    # pyproject dependencies; this only orders loading and checks presence).
    requires: Iterable[str] = ()
    # Home plugins this module needs on the desktop (D48): called with an
    # EdgeInfo each time an edge asks, returns requirements (strings or
    # packaging Requirements). A callable, so the answer can depend on the
    # edge version, its platform and the caller's groups and org relations.
    edge_requirements: Callable[[EdgeInfo], Iterable[Requirement | str]] | None = None
    # What needs the caller's attention (desktop.md badges): called with a QueryCtx for
    # the member, returns a count (assigned tasks not done, unread notifications...).
    # Summed by the built-in ``org.attention`` query. Since 3.1 it may return an
    # ``Attention``: the count, what it is about and the page of the app that shows it.
    attention: Callable[[Any], int | Attention] | None = None
    # Declared permission bindings (V3-D16): which relations grant each of the
    # module's permissions, per object type, e.g. ``{"tasks:read": {"entity":
    # "viewer", "org": "member"}}``. An org admin can override them
    # (``access.Binding.Set``); ``org:self#admin`` grants everything regardless.
    # A binding of the module's own object types may name org relations
    # (``"org:self#storage:manager"``: its holders have the permission on every object of
    # the type), and may bind another module's permission, only on those types: e.g.
    # ``{"access:admin": {"storage:storage": ["org:self#storage:manager"]}}`` lets storage
    # managers grant who uses each storage.
    permissions: Mapping[str, Mapping[str, str | Sequence[str]]] = field(default_factory=dict)
    # Settings keys this module declares (V3-D49): SettingsKey(ref, title=...), named
    # "<namespace>.<name>"; the settings builtin folds their values down the entity tree.
    settings: Iterable[SettingsKey] = ()
    # Object types this module adds to the org's access model (V3-D63): type -> relation ->
    # the subject kinds a tuple may hold ("user", "service", "link", "userset"). The model
    # names them "<namespace>:<type>"; objects are "<namespace>:<type>:<id>".
    access_types: Mapping[str, Mapping[str, Sequence[str]]] = field(default_factory=dict)
    # Extension points (V3-D63): name -> the class every contributed item is an instance of.
    extension_points: Mapping[str, type] = field(default_factory=dict)
    # Contributions to extension points: "<namespace>.<point>" -> items; the namespace is this
    # module's own or one it requires. Read with ModuleContext.contributions(point).
    contributes: Mapping[str, Sequence[Any]] = field(default_factory=dict)
    # Live topics (V3-D77): name -> LiveTopic(read=, publish=), named "<namespace>.<name>";
    # fire-and-forget signals on /live/stream, never stored (typing indicators...).
    live_topics: Mapping[str, LiveTopic] = field(default_factory=dict)
    # Blob purposes (V3-D79): name -> BlobPurpose(write=, read=), named "<namespace>.<name>";
    # uploads with ?for=<purpose>@<object> are checked and linked, reads follow the links.
    blob_purposes: Mapping[str, BlobPurpose] = field(default_factory=dict)
    # Org relations (V3-D84, module API 3.0): OrgRelationRef("<namespace>", "<name>", title=...)
    # adds the relation "<namespace>:<name>" on org; bind the module's permissions to it
    # (permissions={PERM: {"org": ["admin", REF.relation]}}). Subjects: user, service, link,
    # userset; no "*", no includes.
    org_relations: Iterable[OrgRelationRef] = ()
    # Entity types this module needs (module API 3.1, V3-D89): defined when the org starts, unless
    # a type of that name was ever defined. The module's reactions may create and change entities
    # of these types (ReactionCtx.dispatch_entity).
    entity_types: Iterable[DefineEntityType] = ()

    aggregates: dict[str, AggregateSpec] = field(default_factory=dict, init=False)
    commands: dict[tuple[str, str], CommandSpec] = field(default_factory=dict, init=False)
    queries: dict[str, QuerySpec] = field(default_factory=dict, init=False)
    projections: dict[str, Projection] = field(default_factory=dict, init=False)
    reactions: dict[str, ReactionSpec] = field(default_factory=dict, init=False)
    background_tasks: dict[str, BackgroundSpec] = field(default_factory=dict, init=False)
    pages: dict[str, PageSpec] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        if not NAMESPACE_RE.match(self.namespace):
            raise ModuleDefinitionError(f"Invalid module namespace {self.namespace!r}")
        Version(self.version)  # validates
        SpecifierSet(self.org_api)
        self.rebuild_on_upgrade = tuple(self.rebuild_on_upgrade)
        self.requires = tuple(self.requires)
        if self.edge_requirements is not None and not callable(self.edge_requirements):
            raise ModuleDefinitionError(f"{self.namespace}: edge_requirements must be a callable taking an EdgeInfo")
        if self.migrations is not None:
            self.migrations = Path(self.migrations)
        self.settings = tuple(self.settings)
        for key in self.settings:
            if not isinstance(key, SettingsKey):
                raise ModuleDefinitionError(f"{self.namespace}: settings holds SettingsKey(...) declarations")
            if key.ref.namespace != self.namespace:
                raise ModuleDefinitionError(
                    f"settings key {key.name} must be in the module's namespace ('{self.namespace}.<name>')"
                )
            check_settings_model(key.name, key.model)
            if key.levels not in SETTINGS_LEVELS:
                raise ModuleDefinitionError(
                    f"settings key {key.name}: levels must be one of {', '.join(SETTINGS_LEVELS)}, not {key.levels!r}"
                )
            if key.check is not None and not callable(key.check):
                raise ModuleDefinitionError(f"settings key {key.name}: check must be a callable(ctx, values)")
            for perm in (key.read, key.write):
                if perm is not None:
                    self._check_permission(perm)
        self._check_extensions()
        self.org_relations = tuple(self.org_relations)
        for ref in self.org_relations:
            if not isinstance(ref, OrgRelationRef):
                raise ModuleDefinitionError(f"{self.namespace}: org_relations holds OrgRelationRef(...) declarations")
            if ref.namespace != self.namespace:
                raise ModuleDefinitionError(
                    f"org relation {ref.relation} must be in the module's namespace ('{self.namespace}:<name>')"
                )
        self.entity_types = tuple(self.entity_types)
        for etype in self.entity_types:
            if not isinstance(etype, DefineEntityType):
                raise ModuleDefinitionError(f"{self.namespace}: entity_types holds DefineEntityType(...) items")
        if len({r.relation for r in self.org_relations}) != len(self.org_relations):
            raise ModuleDefinitionError(f"{self.namespace}: an org relation is declared twice")
        self.permissions = {p: dict(b) for p, b in self.permissions.items()}
        own_types = {f"{self.namespace}:{t}" for t in self.access_types}
        for perm, bindings in self.permissions.items():
            if perm != AUTHENTICATED and not perm.startswith(self.namespace + ":"):
                # Another module's permission: only on this module's own object types.
                foreign = sorted(set(bindings) - own_types)
                if foreign or not bindings:
                    raise ModuleDefinitionError(
                        f"{self.namespace}: {perm!r} is another module's permission: bind it only on this "
                        f"module's own object types ({', '.join(sorted(own_types)) or 'none declared'}), "
                        f"not on {', '.join(foreign) or 'nothing'}"
                    )
            else:
                self._check_permission(perm)
            for type_name, rels in bindings.items():
                if not isinstance(type_name, str) or not (
                    isinstance(rels, str) or all(isinstance(r, str) for r in rels)
                ):
                    raise ModuleDefinitionError(f"{perm}: bindings map an object type to relation names")

    # -- helpers -------------------------------------------------------

    def _check_extensions(self) -> None:
        from tgzr.orgs.org.access.model import SUBJECT_KINDS

        ns = self.namespace
        self.access_types = {
            t: {r: tuple(kinds) for r, kinds in rels.items()} for t, rels in dict(self.access_types).items()
        }
        for type_name, rels in self.access_types.items():
            if not NAME_RE.match(type_name):
                raise ModuleDefinitionError(f"{ns}: object type {type_name!r}: write a name like 'storage'")
            if not rels:
                raise ModuleDefinitionError(f"{ns}: object type {type_name!r} has no relation")
            for rel, kinds in rels.items():
                if not NAME_RE.match(rel) or rel == "parent":
                    raise ModuleDefinitionError(f"{ns}: {type_name} relation {rel!r}: write a name like 'user'")
                unknown = sorted(set(kinds) - (SUBJECT_KINDS - {"*"}))
                if not kinds or unknown:
                    raise ModuleDefinitionError(
                        f"{ns}: {type_name}#{rel} takes subject kinds among "
                        f"{sorted(SUBJECT_KINDS - {'*'})}, got {list(kinds)}"
                    )
        self.blob_purposes = dict(self.blob_purposes)
        for name, purpose in self.blob_purposes.items():
            if not NAME_RE.match(name):
                raise ModuleDefinitionError(f"{ns}: blob purpose {name!r}: write a name like 'attachments'")
            if not isinstance(purpose, BlobPurpose):
                raise ModuleDefinitionError(f"{ns}: blob purpose {name!r} needs a BlobPurpose, got {purpose!r}")
        self.live_topics = dict(self.live_topics)
        for name, topic in self.live_topics.items():
            if not NAME_RE.match(name):
                raise ModuleDefinitionError(f"{ns}: live topic {name!r}: write a name like 'typing'")
            if not isinstance(topic, LiveTopic):
                raise ModuleDefinitionError(f"{ns}: live topic {name!r} needs a LiveTopic, got {topic!r}")
        self.extension_points = dict(self.extension_points)
        for point, cls in self.extension_points.items():
            if not NAME_RE.match(point):
                raise ModuleDefinitionError(f"{ns}: extension point {point!r}: write a name like 'types'")
            if not isinstance(cls, type):
                raise ModuleDefinitionError(f"{ns}: extension point {point!r} needs a class, got {cls!r}")
        self.contributes = {k: tuple(v) for k, v in dict(self.contributes).items()}
        for key in self.contributes:
            target, _, point = key.partition(".")
            if not NAMESPACE_RE.match(target) or not NAME_RE.match(point):
                raise ModuleDefinitionError(f"{ns}: contributes {key!r}: write '<namespace>.<point>'")
            if target != ns and target not in self.requires:
                raise ModuleDefinitionError(
                    f"{ns} contributes to {key} but does not require {target!r}: add it to requires"
                )

    def _check_permission(self, perm: str) -> None:
        if perm == AUTHENTICATED:
            return  # built-in modules only: the loader refuses it elsewhere
        if not perm.startswith(self.namespace + ":") or len(perm) <= len(self.namespace) + 1:
            raise ModuleDefinitionError(
                f"Permission {perm!r} must be in the module's namespace ('{self.namespace}:<action>')"
            )

    def _owns_topic(self, topic: str) -> bool:
        return topic.startswith(self.namespace + ".")

    # -- declarations ----------------------------------------------------

    def aggregate(self, cls: type[OrgAggregate], *, read_permission: str) -> type[OrgAggregate]:
        if not self._owns_topic(cls.TOPIC):
            raise ModuleDefinitionError(f"Aggregate TOPIC {cls.TOPIC!r} must start with '{self.namespace}.'")
        self._check_permission(read_permission)
        self.aggregates[cls.TOPIC] = AggregateSpec(cls, cls.TOPIC, self.namespace, read_permission)
        return cls

    def command(
        self,
        target: CommandRef[Any] | type[OrgAggregate],
        name: str | None = None,
        *,
        permission: str,
        creates: bool | None = None,
        aggregate: type[OrgAggregate] | None = None,
        on: Any = "org:self",
        extends: str | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Declare a command handler: ``command(contract_ref, aggregate=Agg, ...)``
        (module API 2) or ``command(Agg, "name", ...)``. ``extends="task"`` declares an
        entity extension command: the aggregate's id is a ``task`` entity's id, and
        the first command on an entity starts the extension's stream."""
        self._check_permission(permission)
        ref: CommandRef[Any] | None = None
        if isinstance(target, CommandRef):
            ref = target
            if aggregate is None:
                raise ModuleDefinitionError(f"{ref.name}: pass aggregate=<the aggregate class>")
            if ref.stream_type != aggregate.TOPIC:
                raise ModuleDefinitionError(
                    f"{ref.name} names stream type {ref.stream_type!r}, not {aggregate.TOPIC!r}"
                )
            if creates is not None and creates != ref.creates:
                raise ModuleDefinitionError(f"{ref.name}: creates= disagrees with the contract")
            aggregate_cls, name, creates = aggregate, ref.command_name, ref.creates
        else:
            aggregate_cls = target
            if name is None:
                raise ModuleDefinitionError("command(Aggregate, name, ...) needs a name")
            creates = bool(creates)
        cmd_name: str = name
        cmd_creates: bool = creates

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            if aggregate_cls.TOPIC not in self.aggregates:
                raise ModuleDefinitionError(f"Declare {aggregate_cls.TOPIC} with module.aggregate() first")
            hints = typing.get_type_hints(fn)
            model = hints.get("payload", NoPayload)
            if ref is not None:
                if "payload" in hints and model is not ref.payload_model:
                    raise ModuleDefinitionError(
                        f"{fn.__qualname__}: payload is {model.__name__}, the contract says {ref.payload_model.__name__}"
                    )
                model = ref.payload_model
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                raise ModuleDefinitionError(f"{fn.__qualname__}: 'payload' must be a pydantic model")
            name = cmd_name
            creates = cmd_creates
            key = (aggregate_cls.TOPIC, name)
            if key in self.commands:
                raise ModuleDefinitionError(f"Duplicate command {key}")
            self.commands[key] = CommandSpec(
                aggregate_type=aggregate_cls.TOPIC,
                name=name,
                module=self.namespace,
                handler=fn,
                payload_model=model,
                permission=permission,
                creates=creates,
                description=(fn.__doc__ or "").strip(),
                on=on,
                ref=ref,
                extends=extends,
            )
            return fn

        return deco

    def query(
        self,
        target: QueryRef[Any, Any] | str,
        *,
        permission: str,
        projections: Iterable[str] | None = None,
        on: Any = "org:self",
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Declare a query handler: ``query(contract_ref, ...)`` (module API 2) or ``query("name", ...)``."""
        self._check_permission(permission)
        ref = target if isinstance(target, QueryRef) else None
        if ref is not None and ref.namespace != self.namespace:
            raise ModuleDefinitionError(f"{ref.name} is not a query of module {self.namespace!r}")
        name = ref.query_name if ref is not None else str(target)

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            hints = typing.get_type_hints(fn)
            model = hints.get("params", NoPayload)
            response = hints.get("return", Any)
            if ref is not None:
                if "params" in hints and model is not ref.params_model:
                    raise ModuleDefinitionError(
                        f"{fn.__qualname__}: params is {model.__name__}, the contract says {ref.params_model.__name__}"
                    )
                model, response = ref.params_model, ref.result_model
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                raise ModuleDefinitionError(f"{fn.__qualname__}: 'params' must be a pydantic model")
            self.queries[name] = QuerySpec(
                module=self.namespace,
                name=name,
                handler=fn,
                params_model=model,
                permission=permission,
                projections=tuple(projections) if projections is not None else (),
                response_type=response,
                description=(fn.__doc__ or "").strip(),
                on=on,
                ref=ref,
            )
            return fn

        return deco

    def projection(self, projection: Projection) -> Projection:
        if not projection.name.startswith(self.namespace + "."):
            raise ModuleDefinitionError(f"Projection name {projection.name!r} must start with '{self.namespace}.'")
        # Built-in modules may keep another built-in namespace's tables (the entities
        # tree projection keeps the access closure index, V3-D17).
        shared = tuple(getattr(projection, "shared_table_prefixes", ())) if self.publisher == "tgzr.orgs.org" else ()
        for table in projection.metadata.tables.values():
            if not table.name.startswith((self.namespace + "_", *shared)):
                raise ModuleDefinitionError(f"Table {table.name!r} must start with '{self.namespace}_'")
        self.projections[projection.name] = projection
        return projection

    def page(
        self,
        name: str,
        *,
        permission: str,
        projections: Iterable[str] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Declare a UI page, ``fn(ctx: QueryCtx) -> dict`` returning a remote_ui
        document. Before it runs, the module's projections (or ``projections``)
        catch up with the log, so a page reloaded after a command shows it."""
        self._check_permission(permission)

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            if name in self.pages:
                raise ModuleDefinitionError(f"Duplicate page {name!r}")
            self.pages[name] = PageSpec(
                module=self.namespace,
                name=name,
                handler=fn,
                permission=permission,
                projections=tuple(projections) if projections is not None else (),
                description=(fn.__doc__ or "").strip(),
            )
            return fn

        return deco

    def used_permissions(self) -> set[str]:
        """Every permission this module's declarations use (not
        ``authenticated``, which is no permission)."""
        perms = {a.read_permission for a in self.aggregates.values()}
        perms |= {c.permission for c in self.commands.values()}
        perms |= {q.permission for q in self.queries.values()}
        perms |= {p.permission for p in self.pages.values()}
        return perms - {AUTHENTICATED}

    def reaction(
        self, *event_types: str, name: str | None = None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            rname = name or fn.__name__
            self.reactions[rname] = ReactionSpec(self.namespace, rname, frozenset(event_types), fn)
            return fn

        return deco

    def background(self, *, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Declare a background task (module API 3.2): ``fn(ctx: BackgroundCtx)`` runs in its own
        thread while the org is up, for instance to keep a connection to another system. It must
        return soon after ``ctx.stopping`` is set. When it raises, it is started again after a
        delay; when it returns, it is done until the org starts again."""

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            bname = name or fn.__name__
            if bname in self.background_tasks:
                raise ModuleDefinitionError(f"Duplicate background task {bname!r}")
            self.background_tasks[bname] = BackgroundSpec(self.namespace, bname, fn)
            return fn

        return deco

    # -- introspection ---------------------------------------------------

    def info(self) -> dict[str, Any]:
        return {
            "namespace": self.namespace,
            "version": self.version,
            "publisher": self.publisher,
            "org_api": self.org_api,
            "description": self.description,
        }

    def describe(self) -> dict[str, Any]:
        """:meth:`info` plus what the module declares (D39: ``GET /modules``)."""
        return self.info() | {
            "requires": list(self.requires),
            "edge_requirements": self.edge_requirements is not None,
            "attention": self.attention is not None,
            "access_types": sorted(f"{self.namespace}:{t}" for t in self.access_types),
            "extension_points": sorted(self.extension_points),
            "contributes": {k: len(v) for k, v in self.contributes.items()},
            "aggregates": [
                {
                    "type": a.type,
                    "read_permission": a.read_permission,
                    "event_types": event_types(a.cls),
                    "events": [
                        {
                            "type": e.TOPIC,
                            "version": e.class_version,
                            "schema": f"/schemas/{e.TOPIC}/v{e.class_version}",
                        }
                        for e in sorted(
                            (
                                v
                                for v in vars(a.cls).values()
                                if isinstance(v, type)
                                and getattr(v, "TOPIC", "")
                                and v.TOPIC.startswith(a.type + ".")
                                and hasattr(v, "class_version")
                            ),
                            key=lambda v: v.TOPIC,
                        )
                    ],
                }
                for a in self.aggregates.values()
            ],
            "commands": [
                {
                    "command": f"{c.aggregate_type}.{c.name}",
                    "aggregate_type": c.aggregate_type,
                    "name": c.name,
                    "description": c.description,
                    "permission": c.permission,
                    "creates": c.creates,
                    "method": "POST",
                    "path": "/commands",
                    "payload_schema": c.payload_model.model_json_schema(),
                }
                for c in self.commands.values()
            ],
            "queries": [
                {
                    "query": f"{self.namespace}.{q.name}",
                    "name": q.name,
                    "description": q.description,
                    "permission": q.permission,
                    "method": "POST",
                    "path": "/queries",
                    "get_path": f"/queries/{self.namespace}/{q.name}",
                    "params_schema": q.params_model.model_json_schema(),
                }
                for q in self.queries.values()
            ],
            "pages": [
                {
                    "name": pg.name,
                    "description": pg.description,
                    "permission": pg.permission,
                    "method": "GET",
                    "path": pg.path,
                }
                for pg in self.pages.values()
            ],
            "reactions": [{"name": r.name, "event_types": sorted(r.event_types)} for r in self.reactions.values()],
            "background_tasks": sorted(self.background_tasks),
            "projections": list(self.projections),
        }
