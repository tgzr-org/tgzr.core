"""Built-in ``org`` module: org roles as events (D46).

Each org role is an ``org.Role`` aggregate. The ``org.roles`` projection
(table ``org_roles``, see :mod:`tgzr.orgs.org.roles`) is what authentication
reads, through the in-memory :class:`~tgzr.orgs.org.roles.RoleBook`.

* ``admin`` is built in (always ``*``): it cannot be created, changed or
  deleted here.
* Who has which role is org membership (D52, :mod:`.members`) and API
  tokens; only role -> permissions lives here. ``ROLE_PERMISSIONS`` is the
  seed, in effect until the first role event.
* A caller may only manage a role whose permissions (before and after the
  change) they hold themselves, like service grants (V3-D12).
* The ``admin`` page is a remote_ui document; the admin UI renders it and its
  buttons call this module's command routes with the user's own token.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import delete, insert, select, update
from tgzr.libs.nice.tools.remote_ui import RemoteUI
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import org as contract
from tgzr.orgs.contract.builtins.org import CreateRole, RoleRow, SetPermissions
from tgzr.orgs.org.auth import AUTHENTICATED, ORG_PERMISSIONS, _grants
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EventFilter,
    Module,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    StoredEvent,
    event,
)
from tgzr.orgs.org.roles import ADMIN_ROLE, ROLES_PROJECTION, org_roles, roles_md

PERM_ROLES_READ = "org:roles:read"
PERM_ROLES_ADMIN = "org:roles:admin"

# The schema version of this module's projection, not the package version:
# bump it (with rebuild_on_upgrade if needed) when its tables change.
# 1.1.0: org_members (D52).
module = Module(
    namespace="org",
    version="1.1.0",
    publisher="tgzr.orgs.org",
    description="Org roles, members and module changes (built in)",
    # V3-D55: enrolling a reactor host is for org admins and people given org:self#reactor_host.
    permissions={"org:hosts:enroll": {"org": ["admin", "reactor_host"]}},
)

ROLE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
PERMISSION_RE = re.compile(r"^(\*|[a-z][a-z0-9_]*:(\*|[a-z0-9_][a-z0-9_.:-]*))$")


def check_permissions(perms: list[str]) -> list[str]:
    out = list(dict.fromkeys(p.strip() for p in perms if p.strip()))
    bad = [p for p in out if not PERMISSION_RE.match(p)]
    if bad:
        raise ValueError(f"invalid permission(s): {', '.join(bad)} (use '*', '<ns>:*' or '<ns>:<action>')")
    return out


def _split(v: Any) -> Any:
    # API callers may send "a:b, c:d" as well as a list.
    return re.split(r"[\s,]+", v) if isinstance(v, str) else v


class Role(OrgAggregate):
    TOPIC = "org.Role"

    class Created(OrgAggregate.Created):
        TOPIC = "org.Role.Created"
        name: str
        permissions: list[str]

    class PermissionsSet(OrgAggregate.Event):
        TOPIC = "org.Role.PermissionsSet"
        permissions: list[str]

    class Deleted(OrgAggregate.Event):
        TOPIC = "org.Role.Deleted"

    @event(Created)
    def __init__(self, name: str, permissions: list[str]) -> None:
        self.name = name
        self.permissions = list(permissions)
        self.deleted = False

    @event(PermissionsSet)
    def _set_permissions(self, permissions: list[str]) -> None:
        self.permissions = list(permissions)

    @event(Deleted)
    def _delete(self) -> None:
        self.deleted = True


module.aggregate(Role, read_permission=PERM_ROLES_READ)


# -- commands ---------------------------------------------------------------------


def _check(ctx: CommandCtx, perms: list[str]) -> list[str]:
    try:
        perms = check_permissions(perms)
    except ValueError as e:
        raise CommandRejected(str(e)) from None
    _check_cap(ctx, perms)
    return perms


def _check_cap(ctx: CommandCtx, perms: list[str]) -> None:
    above = [p for p in perms if not _grants(ctx.principal.permissions, p)]
    if above:
        raise CommandRejected(f"beyond your own permissions: {', '.join(above)}")


def _live_names(ctx: CommandCtx) -> set[str]:
    """Names of the roles that exist, read from the log itself (not the
    projection, which may lag or not be running, e.g. in the CLI)."""
    flt = EventFilter(event_types=frozenset({Role.Created.TOPIC, Role.Deleted.TOPIC}))
    names: dict[str, str] = {}
    after = 0
    while batch := ctx.module.read_events(after=after, limit=500, filter=flt):
        for ev in batch:
            if ev.event_type == Role.Created.TOPIC:
                names[ev.aggregate_id] = ev.data["name"]
            else:
                names.pop(ev.aggregate_id, None)
        after = batch[-1].position
    return set(names.values())


@module.command(contract.create_role, aggregate=Role, permission=PERM_ROLES_ADMIN)
def create(ctx: CommandCtx, payload: CreateRole) -> Role:
    """Create an org role (or re-create a deleted one)."""
    name = payload.name.strip()
    if name == ADMIN_ROLE:
        raise CommandRejected("'admin' is built in and always grants '*'")
    if not ROLE_NAME_RE.match(name):
        raise CommandRejected("role names are lowercase letters, digits, '_' and '-', starting with a letter")
    perms = _check(ctx, payload.permissions)
    if name in _live_names(ctx):
        raise CommandRejected(f"role {name!r} already exists")
    return Role(name=name, permissions=perms)


def _live(role: Role) -> None:
    if role.deleted:
        raise CommandRejected(f"role {role.name!r} was deleted")


@module.command(contract.set_role_permissions, aggregate=Role, permission=PERM_ROLES_ADMIN)
def set_permissions(ctx: CommandCtx, role: Role, payload: SetPermissions) -> None:
    """Replace the permissions a role grants."""
    _live(role)
    _check_cap(ctx, role.permissions)
    perms = _check(ctx, payload.permissions)
    if perms != role.permissions:
        role._set_permissions(perms)


@module.command(contract.delete_role, aggregate=Role, permission=PERM_ROLES_ADMIN)
def delete_role(ctx: CommandCtx, role: Role, payload: NoPayload) -> None:
    """Delete a role. Members and tokens holding it no longer get anything from it."""
    _live(role)
    _check_cap(ctx, role.permissions)
    role._delete()


# -- projection -------------------------------------------------------------------


class RolesProjection(Projection):
    name = ROLES_PROJECTION
    metadata = roles_md

    def handle(self, conn, ev: StoredEvent) -> None:
        t = org_roles
        match ev.event_type:
            case "org.Role.Created":
                # A new aggregate takes over a deleted role's name.
                conn.execute(delete(t).where(t.c.name == ev.data["name"]))
                conn.execute(
                    insert(t).values(
                        name=ev.data["name"],
                        role_id=ev.aggregate_id,
                        permissions=list(ev.data["permissions"]),
                        deleted=False,
                    )
                )
            case "org.Role.PermissionsSet":
                conn.execute(
                    update(t).where(t.c.role_id == ev.aggregate_id).values(permissions=list(ev.data["permissions"]))
                )
            case "org.Role.Deleted":
                conn.execute(update(t).where(t.c.role_id == ev.aggregate_id).values(deleted=True))


module.projection(RolesProjection())


# -- query ------------------------------------------------------------------------


def _rows(ctx: QueryCtx) -> tuple[list[RoleRow], str]:
    stored = ctx.conn.execute(select(org_roles).order_by(org_roles.c.name)).all()
    out = [RoleRow(name=ADMIN_ROLE, permissions=["*"], source="builtin")]
    if not stored:
        seed = ctx.module.org.roles.seed
        out += [RoleRow(name=n, permissions=sorted(seed[n]), source="seed") for n in sorted(seed)]
        return out, "seed"
    out += [
        RoleRow(name=r.name, permissions=list(r.permissions), source="events", role_id=r.role_id)
        for r in stored
        if not r.deleted
    ]
    return out, "events"


@module.query(contract.attention, permission=AUTHENTICATED)
def attention(ctx: QueryCtx, params: NoParams) -> contract.AttentionResult:
    """The sum of every module's ``Module(attention=fn)`` for the caller (desktop badges).
    A failing module counts 0 (logged): a badge never breaks the client."""
    import logging

    by_module: dict[str, int] = {}
    for ns, lm in ctx.module.org.registry.modules.items():
        fn = lm.module.attention
        if fn is None:
            continue
        mctx = QueryCtx(ctx.module.org.commands.module_context(ns), ctx.principal, ctx.conn)
        try:
            by_module[ns] = max(0, int(fn(mctx)))
        except Exception:  # noqa: BLE001 - one module must not break the badge
            logging.getLogger(__name__).exception("attention of module %s failed", ns)
            by_module[ns] = 0
    return contract.AttentionResult(count=sum(by_module.values()), by_module=by_module)


@module.query(contract.list_roles, permission=PERM_ROLES_READ)
def roles(ctx: QueryCtx, params: NoParams) -> list[RoleRow]:
    """Effective org roles: built-in admin, then the seed or the stored roles."""
    return _rows(ctx)[0]


# -- admin page (remote_ui) -------------------------------------------------------


def _known_permissions(ctx: QueryCtx, extra: list[str]) -> list[str]:
    org = ctx.module.org
    declared = org.registry.permissions() | set(ORG_PERMISSIONS)
    wildcards = {"*"} | {f"{p.split(':', 1)[0]}:*" for p in declared}
    return sorted(declared | wildcards | set(extra))


@module.page("admin", permission=PERM_ROLES_ADMIN)
def admin_page(ctx: QueryCtx) -> dict[str, Any]:
    """Manage org roles and the permissions they grant."""
    rows, source = _rows(ctx)
    me = ctx.principal.permissions
    create_role = f"{Role.TOPIC}.create"
    ui = RemoteUI()
    act = ui.actions

    ui.label("Roles").classes("text-2xl")
    ui.markdown(
        "Each org role grants permissions. Who has which role is set on the Members page, "
        "and on services. Changes apply within a second, without a restart."
    ).classes("opacity-70")
    if source == "seed":
        with ui.card().classes("w-full bg-amber-100 dark:bg-amber-900").mark("seed-banner"):
            ui.markdown(
                "These roles come from **`ROLE_PERMISSIONS` in the org's `.env`** (the seed). "
                "Saving any role stores roles in the org from then on: the seed roles you did not save "
                "stop applying. **Keep all** stores every seed role as it is."
            )
            ui.button(
                "Keep all",
                icon="save",
                on_click=[
                    *[
                        act.command(create_role, payload={"name": r.name, "permissions": r.permissions})
                        for r in rows
                        if r.source == "seed"
                    ],
                    act.notify("Seed roles stored", type="positive"),
                    act.reload(),
                ],
            ).mark("keep-seed")

    with ui.column().classes("w-full gap-2").mark("roles"):
        for r in rows:
            mine = all(_grants(me, p) for p in r.permissions)
            with ui.row().classes("w-full items-center gap-4 border-b py-2 no-wrap").mark(f"role-{r.name}"):
                ui.label(r.name).classes("font-medium min-w-32")
                if r.source == "builtin":
                    ui.chip("*", color="grey")
                    ui.label("built in, always every permission").classes("opacity-70")
                    continue
                perms_marker = f"perms-{r.name}"
                ui.select(
                    _known_permissions(ctx, r.permissions),
                    value=list(r.permissions),
                    multiple=True,
                    with_input=True,
                    label="Permissions",
                ).classes("grow").props("use-chips" + ("" if mine else " disable")).mark(perms_marker)
                if not mine:
                    ui.label("beyond your permissions").classes("opacity-70").tooltip(
                        "You can only manage roles whose permissions you hold yourself."
                    )
                    continue
                if r.source == "seed":
                    save = act.command(create_role, payload={"name": r.name}, values={"permissions": perms_marker})
                else:
                    save = act.command(f"{Role.TOPIC}.set_permissions", r.role_id, values={"permissions": perms_marker})
                ui.button(
                    icon="save", on_click=[save, act.notify(f"Saved {r.name}", type="positive"), act.reload()]
                ).props("flat round").tooltip("Save").mark(f"save-{r.name}")
                if r.source == "events":
                    ui.button(
                        icon="delete",
                        color="negative",
                        on_click=[
                            act.command(f"{Role.TOPIC}.delete", r.role_id),
                            act.notify(f"Deleted {r.name}"),
                            act.reload(),
                        ],
                    ).props("flat round").tooltip("Delete").mark(f"delete-{r.name}")

    with ui.card().classes("w-full").mark("new-role"):
        ui.label("New role").classes("text-lg")
        with ui.row().classes("w-full items-center gap-4 no-wrap"):
            ui.input("Name", placeholder="e.g. reactor").mark("new-name")
            ui.select(
                _known_permissions(ctx, []), value=[], multiple=True, with_input=True, label="Permissions"
            ).classes("grow").props("use-chips").mark("new-perms")
            ui.button(
                "Create",
                icon="add",
                on_click=[
                    act.command(create_role, values={"name": "new-name", "permissions": "new-perms"}),
                    act.notify("Role created", type="positive"),
                    act.reload(),
                ],
            ).mark("create-role")
    return ui.dump()
