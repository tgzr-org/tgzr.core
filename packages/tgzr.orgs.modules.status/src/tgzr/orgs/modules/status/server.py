"""The org side of entity statuses (V3-D75, status.md).

- **Schemes** are contributed to the extension point ``status.schemes`` as
  :class:`SchemeProvider` (``basic`` and ``production`` by this module); a module adding one
  requires ``status``::

      module = Module(namespace="acme_status", requires=("status",),
                      contributes={"status.schemes": [SchemeProvider("acme", "Acme", (...))]}, ...)

- **The settings key** ``status.scheme`` (V3-D49): entity type -> scheme name, at any level,
  each entry cascading on its own. Its check refuses a scheme that is not installed. Where
  nothing is chosen, a module's own entity types have the scheme it brings for them
  (``SchemeProvider(default_for=("wish",))``).
- **The rule**, contributed to the ``entities`` builtin's ``entities.status_checks`` (module
  API 2.4): a type without a scheme takes any status; with one, ``""`` or one of its
  statuses. Checked on create and ``change_status`` only.
- **Queries** (``status:read``, every member): ``status.schemes`` and ``status.choices``.
- No events and no tables: the status stays on the entity.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from tgzr.orgs.contract import NoParams
from tgzr.orgs.org.modules import (
    CommandRejected,
    Module,
    ModuleContext,
    ModuleDefinitionError,
    QueryCtx,
    SettingsKey,
    StatusCheck,
)

from . import contract
from ._version import __version__
from .contract import ChoicesParams, EntityChoices, SchemeInfo, StatusDef, StatusMeaning, check_name

__all__ = [
    "BASIC",
    "PRODUCTION",
    "SchemeProvider",
    "check_settings",
    "check_status",
    "module",
    "providers",
    "scheme_of",
]

PERM_READ = "status:read"


@dataclass(frozen=True)
class SchemeProvider:
    """A scheme on the org: its name, its title and its statuses, in order."""

    name: str
    title: str
    statuses: tuple[StatusDef, ...]
    description: str = ""
    default_for: tuple[str, ...] = ()  # entity types of the same module: their scheme until one is chosen

    def __post_init__(self) -> None:
        try:
            check_name("status scheme", self.name)
        except ValueError as e:
            raise ModuleDefinitionError(str(e)) from None
        if not self.statuses:
            raise ModuleDefinitionError(f"status scheme {self.name!r}: it has no status")
        names = self.codes
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ModuleDefinitionError(f"status scheme {self.name!r}: {', '.join(twice)} given twice")

    @property
    def codes(self) -> list[str]:
        return [s.code for s in self.statuses]

    def info(self) -> SchemeInfo:
        return SchemeInfo(name=self.name, title=self.title, description=self.description, statuses=list(self.statuses))


def _s(code: str, label: str, color: str, meaning: StatusMeaning) -> StatusDef:
    return StatusDef(code=code, label=label, color=color, meaning=meaning)


BASIC = SchemeProvider(
    "basic",
    "Basic",
    (
        _s("todo", "To do", "grey", "not_started"),
        _s("in_progress", "In progress", "blue", "in_progress"),
        _s("done", "Done", "green", "done"),
        _s("cancel", "Cancelled", "grey-6", "omitted"),
    ),
    description="To do, in progress, done; the statuses of the basic collection type",
)

PRODUCTION = SchemeProvider(
    "production",
    "Production",
    (
        _s("waiting", "Waiting", "grey", "waiting"),
        _s("ready", "Ready to start", "cyan-7", "not_started"),
        _s("in_progress", "In progress", "blue", "in_progress"),
        _s("review", "Pending review", "orange", "waiting"),
        _s("retake", "Retake", "red", "error"),
        _s("approved", "Approved", "green", "done"),
        _s("on_hold", "On hold", "purple", "waiting"),
        _s("omitted", "Omitted", "grey-6", "omitted"),
    ),
    description="Shots, assets and tasks through review: waiting to approved, with retakes",
)


def providers(ctx: ModuleContext) -> dict[str, SchemeProvider]:
    """The installed schemes by name; two modules giving one name are an error."""
    found: dict[str, SchemeProvider] = {}
    for p in ctx.contributions("status.schemes"):
        if p.name in found:
            raise CommandRejected(f"two installed modules provide the status scheme {p.name!r}: uninstall one")
        found[p.name] = p
    return found


def scheme_name(ctx: ModuleContext, chosen: Mapping[str, str], entity_type: str) -> str | None:
    """The scheme of a type: the one ``chosen`` in the settings, else its own module's, or None."""
    if entity_type in chosen:
        return chosen[entity_type]
    return next((p.name for p in ctx.contributions("status.schemes") if entity_type in p.default_for), None)


def scheme_of(ctx: ModuleContext, entity_type: str, at: str | None, *, conn: Any = None) -> SchemeProvider | None:
    """The scheme of the entities of a type at a level, for any module's code (its own context);
    None: any status, or a scheme that is not installed."""
    name = scheme_name(ctx, ctx.settings(contract.scheme_key, at, conn=conn).by_type.root, entity_type)
    return providers(ctx).get(name) if name is not None else None


def check_settings(ctx: ModuleContext, values: Mapping[str, Any]) -> None:
    """``status.scheme`` at one level: every scheme it names is installed."""
    found = providers(ctx)
    missing = sorted({str(n) for n in dict(values.get("by_type") or {}).values() if n not in found})
    if missing:
        raise CommandRejected(
            f"no status scheme {', '.join(missing)} is installed (installed: {', '.join(sorted(found))}): "
            "install the org module providing it"
        )


def check_status(ctx: ModuleContext, entity_type: str, at: str | None, status: str) -> None:
    """The rule (``entities.status_checks``): ``at`` is the entity, or its parent on create."""
    if status == "":
        return
    name = scheme_name(ctx, ctx.settings(contract.scheme_key, at).by_type.root, entity_type)
    if name is None:
        return
    p = providers(ctx).get(name)
    if p is None:
        raise CommandRejected(
            f"the scheme {name!r} of {entity_type} entities is not installed: install the org module "
            f"providing it, or choose another one in the settings ({contract.scheme_key.name})"
        )
    if status not in p.codes:
        raise CommandRejected(
            f"{status!r} is not a status of the scheme {p.title} of {entity_type} entities "
            f"(expected one of: {', '.join(p.codes)})"
        )


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3.1,<4",
    requires=("entities",),  # contributes its status check to the builtin
    description="Entity statuses typed by schemes from modules, one per entity type (V3-D75)",
    permissions={PERM_READ: {"entity": "viewer", "org": "member"}},  # like entities:read
    settings=[
        SettingsKey(
            contract.scheme_key,
            title="Status schemes",
            description="The statuses each entity type may have; a type not listed takes any status",
            read=PERM_READ,  # every member: GUIs need it to offer the statuses
            check=check_settings,
        )
    ],
    extension_points={"schemes": SchemeProvider},
    contributes={
        "status.schemes": [BASIC, PRODUCTION],
        "entities.status_checks": [StatusCheck(contract.NAMESPACE, check_status)],
    },
)


@module.query(contract.schemes, permission=PERM_READ)
def schemes_query(ctx: QueryCtx, params: NoParams) -> list[SchemeInfo]:
    """The installed schemes, with their statuses."""
    return [p.info() for p in sorted(providers(ctx.module).values(), key=lambda p: p.name)]


# Read-your-writes on the entities and the settings it reads (an entity just created, a scheme just set).
@module.query(contract.choices, permission=PERM_READ, projections=("entities.tree", "settings.values"))
def choices_query(ctx: QueryCtx, params: ChoicesParams) -> list[EntityChoices]:
    """What each entity's status may be, in the order given; an entity the caller may not
    read, or that does not exist, is left out.

    The scheme is folded once per level: an entity without its own ``status.scheme`` value
    has its parent's (siblings share one fold), all on the query's connection."""
    from tgzr.orgs.org.builtin.entities import tree
    from tgzr.orgs.org.builtin.settings import values_table as values

    ids = list(dict.fromkeys(params.entity_ids))
    rows = ctx.conn.execute(
        select(tree.c.id, tree.c.type, tree.c.parent_id).where(
            tree.c.id.in_(ids), ctx.visible(tree.c.id, "entities:read")
        )
    )
    found_rows = {r.id: r for r in rows}
    own = set(
        ctx.conn.execute(
            select(values.c.level).where(values.c.key == contract.scheme_key.name, values.c.level.in_(found_rows))
        ).scalars()
    )
    folded: dict[str | None, dict[str, str]] = {}  # level -> entity type -> scheme name

    def by_type(at: str | None) -> dict[str, str]:
        if at not in folded:
            folded[at] = dict(ctx.module.settings(contract.scheme_key, at, conn=ctx.conn).by_type.root)
        return folded[at]

    found = providers(ctx.module)
    out: list[EntityChoices] = []
    for entity_id in ids:
        row = found_rows.get(entity_id)
        if row is None:
            continue
        name = scheme_name(ctx.module, by_type(entity_id if entity_id in own else row.parent_id), row.type)
        p = found.get(name) if name is not None else None
        out.append(
            EntityChoices(
                entity_id=entity_id,
                type=row.type,
                scheme=name,
                installed=name is None or p is not None,
                statuses=list(p.statuses) if p is not None else [],
            )
        )
    return out
