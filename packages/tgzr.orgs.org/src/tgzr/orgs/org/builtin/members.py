"""Built-in ``org`` module: org membership (D52).

Each member is an ``org.Member`` aggregate: invited by email with groups, then
activated by their first sign-in, which binds (issuer, subject) and writes the
group memberships (V3-D84). See :mod:`tgzr.orgs.org.members` for how
authentication uses it.

* ``invite``, ``suspend``, ``reactivate``, ``remove`` need ``org:members:admin``.
  A caller may only invite into groups whose memberships they may grant
  (``access:admin`` on ``group:<id>``), may act on an org admin only as an
  org admin, and may not suspend or remove their own membership. Group
  memberships change on the Access page (``access.Tuple``), not here.
* ``activate`` and ``refresh_profile`` are refused to anyone but the org
  itself: the first sign-in binds the member, and later sign-ins keep the
  name and the (verified) email in step with the identity provider.
* ``set_display_name`` (V3-D89): what a member is called in this org, chosen by themselves.
* Emails and names are personal data (data subject: the member).
* ``org.Membership`` (one stream): the open-membership policy (V3-D38). With it
  open, a person of the org's issuer who has no invitation becomes a member at
  their first sign-in, in the policy's groups (``set_policy`` needs
  ``org:members:admin`` and ``access:admin`` on those groups).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import JSON, Boolean, Column, MetaData, String, Table, delete, func, insert, select, update
from tgzr.libs.nice.tools.remote_ui import RemoteUI
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import org as contract
from tgzr.orgs.contract.builtins.org import (
    MEMBERSHIP_POLICY_STREAM_ID,
    ActivateMember,
    InviteMember,
    MemberRow,
    MembershipPolicyRow,
    MembersParams,
    RefreshProfile,
    SetDisplayName,
    SetMembershipPolicy,
)
from tgzr.orgs.eventstore import AggregateNotFound, Unchanged
from tgzr.orgs.org.auth import AUTHENTICATED
from tgzr.orgs.org.builtin.org_module import module
from tgzr.orgs.org.members import (
    EMAIL_EVENTS,
    MEMBERS_ACTOR,
    MEMBERS_PROJECTION,
    PERM_MEMBERS_ADMIN,
    PERM_MEMBERS_READ,
    group_member_ids,
    members_md,
    members_query,
    normalize_email,
    org_member_names,
    org_members,
)
from tgzr.orgs.org.modules import (
    CommandCtx,
    CommandRejected,
    EventFilter,
    NoPayload,
    OrgAggregate,
    Projection,
    QueryCtx,
    ReactionCtx,
    StoredEvent,
    event,
)

log = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


class Member(OrgAggregate):
    TOPIC = "org.Member"

    class Invited(OrgAggregate.Created):
        TOPIC = "org.Member.Invited"
        PERSONAL_FIELDS = ("email",)
        email: str
        groups: list[str]

    class Activated(OrgAggregate.Event):
        TOPIC = "org.Member.Activated"
        PERSONAL_FIELDS = ("name", "email")
        issuer: str
        subject: str
        name: str
        email: str

    class ProfileRefreshed(OrgAggregate.Event):
        TOPIC = "org.Member.ProfileRefreshed"
        PERSONAL_FIELDS = ("name", "email")
        name: str
        email: str

    class DisplayNameChosen(OrgAggregate.Event):
        """What the member is called in this org; empty: their sign-in's name again."""

        TOPIC = "org.Member.DisplayNameChosen"
        PERSONAL_FIELDS = ("name",)
        name: str

    class Suspended(OrgAggregate.Event):
        TOPIC = "org.Member.Suspended"

    class Reactivated(OrgAggregate.Event):
        TOPIC = "org.Member.Reactivated"

    class Removed(OrgAggregate.Event):
        TOPIC = "org.Member.Removed"

    @event(Invited)
    def __init__(self, email: str, groups: list[str]) -> None:
        self.email = email
        self.groups = list(groups)
        self.state = "invited"
        self.issuer: str | None = None
        self.subject: str | None = None
        self.name: str | None = None  # the sign-in's
        self.display_name = ""

    @event(Activated)
    def _activate(self, issuer: str, subject: str, name: str, email: str) -> None:
        self.issuer, self.subject, self.name = issuer, subject, name
        self.state = "active"

    @event(ProfileRefreshed)
    def _refresh_profile(self, name: str, email: str) -> None:
        self.name, self.email = name, email

    @event(DisplayNameChosen)
    def _choose_display_name(self, name: str) -> None:
        self.display_name = name

    @event(Suspended)
    def _suspend(self) -> None:
        self.state = "suspended"

    @event(Reactivated)
    def _reactivate(self) -> None:
        self.state = "active"

    @event(Removed)
    def _remove(self) -> None:
        self.state = "removed"


class MembershipPolicy(OrgAggregate):
    """Open membership (V3-D38), on one fixed stream."""

    TOPIC = "org.Membership"

    class PolicySet(OrgAggregate.Event):
        TOPIC = "org.Membership.PolicySet"
        open: bool
        groups: list[str]

    @event(PolicySet)
    def _set(self, open: bool, groups: list[str]) -> None:  # noqa: A002 - the setting's name
        self.open = open
        self.groups = list(groups)


module.aggregate(Member, read_permission=PERM_MEMBERS_READ)
module.aggregate(MembershipPolicy, read_permission=PERM_MEMBERS_READ)


# -- commands ---------------------------------------------------------------------


def _only_the_org(ctx: CommandCtx, what: str) -> None:
    p = ctx.principal
    if not (p.issuer == "org" and p.subject == MEMBERS_ACTOR and p.kind == "system"):
        raise CommandRejected(f"only the org {what}")


GROUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _check_groups(ctx: CommandCtx, groups: list[str]) -> list[str]:
    """Group ids (``td`` for ``group:td``), each one the caller may grant memberships of
    (``access:admin`` on the group): inviting someone into ``admins`` needs what granting
    ``group:admins#member`` directly needs."""
    out = list(dict.fromkeys(g.strip().removeprefix("group:") for g in groups if g.strip()))
    bad = [g for g in out if not GROUP_ID_RE.match(g)]
    if bad:
        raise CommandRejected(f"invalid group id(s): {', '.join(bad)} (letters, digits, '.', '_', '-')")
    beyond = [g for g in out if not ctx.module.allows(ctx.principal, "access:admin", f"group:{g}")]
    if beyond:
        raise CommandRejected(f"you may not add members to: {', '.join(beyond)}")
    return out


def _is_org_admin(ctx: CommandCtx, issuer: str | None, subject: str | None) -> bool:
    if issuer is None or subject is None:
        return False
    from tgzr.orgs.org.auth import Principal

    target = Principal(issuer=issuer, subject=subject, app="")
    return "admin" in ctx.module.org.access_summary(target)["relations"]


def _check_cap_on(ctx: CommandCtx, member: Member) -> None:
    """Acting on an org admin's membership needs org:self#admin (V3-D84: a member manager
    cannot suspend or remove an admin)."""
    me = ctx.principal
    if me.kind == "system" or not _is_org_admin(ctx, member.issuer, member.subject):
        return
    if "admin" not in ctx.module.org.access_summary(me)["relations"]:  # the caller as they are (user, service, link)
        raise CommandRejected("this member is an org admin: only an org admin may change their membership")


def _not_self(ctx: CommandCtx, member: Member, what: str) -> None:
    p = ctx.principal
    if member.issuer is not None and (member.issuer, member.subject) == (p.issuer, p.subject):
        raise CommandRejected(f"you cannot {what} your own membership")


def _not_removed(member: Member) -> None:
    if member.state == "removed":
        raise CommandRejected("this member was removed: invite them again")


def _holder(ctx: CommandCtx, email: str) -> str | None:
    """Who has this email already, or is invited with it. The command is appended only while this
    answer is still true: two first requests made at the same moment never both invite."""
    holder, position = ctx.module.org.member_book.look_up(email, ctx.module.read_events)
    ctx._unchanged = Unchanged(EMAIL_EVENTS, position)  # pyright: ignore[reportPrivateUsage]
    return holder


@module.command(contract.invite_member, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def invite(ctx: CommandCtx, payload: InviteMember) -> Member:
    """Invite someone by email. Their first sign-in with that (verified) email activates the membership."""
    email = normalize_email(payload.email)
    if not EMAIL_RE.match(email):
        raise CommandRejected(f"invalid email: {payload.email!r}")
    groups = _check_groups(ctx, payload.groups)
    if _holder(ctx, email) is not None:
        raise CommandRejected(f"{email} is already a member (or invited)")
    return Member(email=email, groups=groups)


@module.command(contract.set_membership_policy, aggregate=MembershipPolicy, permission=PERM_MEMBERS_ADMIN)
def set_membership_policy(ctx: CommandCtx, payload: SetMembershipPolicy) -> MembershipPolicy:
    """Open membership on or off, and the groups people who join this way are in (V3-D38)."""
    groups = _check_groups(ctx, payload.groups)
    try:
        policy = ctx.load(MembershipPolicy, MEMBERSHIP_POLICY_STREAM_ID)
    except AggregateNotFound:
        policy = MembershipPolicy.blank(MEMBERSHIP_POLICY_STREAM_ID)
    policy._set(open=payload.open, groups=groups)
    return policy


@module.command(contract.suspend_member, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def suspend(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """Refuse the member's requests until reactivated (services are separate)."""
    _not_removed(member)
    _check_cap_on(ctx, member)
    _not_self(ctx, member, "suspend")
    if member.state == "invited":
        raise CommandRejected("this member has not signed in yet: remove the invitation instead")
    if member.state != "suspended":
        member._suspend()


@module.command(contract.reactivate_member, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def reactivate(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """Lift a suspension."""
    _not_removed(member)
    _check_cap_on(ctx, member)
    if member.state == "suspended":
        member._reactivate()


@module.command(contract.remove_member, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def remove(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """End the membership (or cancel an invitation). The person can be invited again."""
    _check_cap_on(ctx, member)
    _not_self(ctx, member, "remove")
    if member.state != "removed":
        member._remove()


@module.reaction(Member.Removed.TOPIC, name="revoke_removed_member_tuples")
def revoke_removed_member_tuples(ctx: ReactionCtx, ev: StoredEvent) -> None:
    """A removed member keeps no relation (V3-D84): every tuple naming their user subject
    (group memberships included) is revoked, so inviting them again grants only what the
    new invitation says. Read from the log, never from a projection that may lag."""
    from tgzr.orgs.contract.builtins.access import TupleDeleted, TupleWritten
    from tgzr.orgs.org.access.closure import principal_subjects
    from tgzr.orgs.org.auth import system_principal

    member = ctx.load(Member, ev.stream_id)
    if member.state != "removed" or member.issuer is None or member.subject is None:
        return  # invited, never signed in: no tuple names them (or invited again since)
    user = principal_subjects(issuer=member.issuer, subject=member.subject)[0]
    held: dict[tuple[str, str], bool] = {}
    flt = EventFilter(event_types=frozenset({TupleWritten.TOPIC, TupleDeleted.TOPIC}))
    after = 0
    while batch := ctx.module.read_events(after=after, limit=500, filter=flt):
        for t in batch:
            if t.data.get("subject") == user:
                held[(t.data["object"], t.data["relation"])] = t.event_type == TupleWritten.TOPIC
        after = batch[-1].position
    who = system_principal(MEMBERS_ACTOR, ("access:admin",))
    commands = ctx.module.org.commands
    for (obj, relation), present in sorted(held.items()):
        if present:
            commands.execute(who, "access.Tuple", "revoke", {"object": obj, "relation": relation, "subject": user})


@module.command(contract.activate_member, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def activate(ctx: CommandCtx, member: Member, payload: ActivateMember) -> None:
    """Recorded by the org at the member's first sign-in; refused for any other caller."""
    _only_the_org(ctx, "activates a membership, at the member's first sign-in")
    if member.state != "invited":
        raise CommandRejected("this membership is already active")
    if normalize_email(payload.email) != member.email:
        raise CommandRejected("the email does not match the invitation")
    member._activate(payload.issuer, payload.subject, payload.name, normalize_email(payload.email))


@module.command(contract.refresh_profile, aggregate=Member, permission=PERM_MEMBERS_ADMIN)
def refresh_profile(ctx: CommandCtx, member: Member, payload: RefreshProfile) -> None:
    """Recorded by the org when a member's name or verified email changed at
    the identity provider; refused for any other caller. Nothing is recorded
    when nothing changed. A new email already held by another member is
    refused (the caller then keeps the old one)."""
    _only_the_org(ctx, "refreshes a member's profile, at sign-in")
    if member.state not in ("active", "suspended"):
        raise CommandRejected(f"this membership is {member.state}")
    email = normalize_email(payload.email)
    if (payload.name, email) == (member.name, member.email):
        return
    if email != member.email:
        holder = _holder(ctx, email)
        if holder is not None and holder != str(member.id):
            raise CommandRejected(f"{email} belongs to another member")
    member._refresh_profile(payload.name, email)


@module.command(contract.set_display_name, aggregate=Member, permission=AUTHENTICATED)
def set_display_name(ctx: CommandCtx, member: Member, payload: SetDisplayName) -> None:
    """What the caller is called in this org (V3-D89); empty: the name of their sign-in."""
    p = ctx.principal
    if p.kind != "user" or (member.issuer, member.subject) != (p.issuer, p.subject):
        raise CommandRejected("only the member themselves chooses their display name")
    if payload.name != member.display_name:
        member._choose_display_name(payload.name)


# -- projection -------------------------------------------------------------------


class MembersProjection(Projection):
    name = MEMBERS_PROJECTION
    metadata = members_md
    holds_personal_data = True
    event_types = frozenset(
        f"org.Member.{name}"
        for name in (
            "Invited", "Activated", "ProfileRefreshed", "DisplayNameChosen", "Suspended", "Reactivated", "Removed"
        )
    )  # fmt: skip

    @staticmethod
    def _named(conn, member_id: str, account_name: str | None) -> bool:
        """The member chose a display name: only what is behind it changes."""
        d = org_member_names
        return bool(conn.execute(update(d).where(d.c.id == member_id).values(account_name=account_name)).rowcount)

    @staticmethod
    def _other(conn, email: str, member_id: str) -> str | None:
        """Another member holding ``email``. New commands never record that; a log written up to
        0.401.2 may hold it (two first requests at the same moment): the first one keeps it."""
        t = org_members
        return conn.execute(select(t.c.id).where(t.c.email == email, t.c.id != member_id)).scalar_one_or_none()

    def handle(self, conn, ev: StoredEvent) -> None:
        t = org_members
        row = t.c.id == ev.stream_id
        v = ev.stream_version
        match ev.event_type:
            case "org.Member.Invited":
                email = ev.data.get("email")
                if email:  # a removed member's row gives way to the new invitation
                    conn.execute(delete(t).where(t.c.email == email, t.c.state == "removed"))
                    if (other := self._other(conn, email, ev.stream_id)) is not None:
                        log.warning("invitation %s left out: member %s has the same email", ev.stream_id, other)
                        return  # its later events find no row
                conn.execute(
                    insert(t).values(
                        id=ev.stream_id,
                        email=email,
                        issuer=None,
                        subject=None,
                        name=None,
                        groups=list(ev.data["groups"]),
                        state="invited",
                        version=v,
                    )
                )
            case "org.Member.Activated":
                if conn.execute(select(t.c.id).where(row)).first() is None:
                    return  # an invitation left out
                iss, sub = ev.data["issuer"], ev.data["subject"]
                conn.execute(delete(t).where(t.c.issuer == iss, t.c.subject == sub, t.c.state == "removed"))
                conn.execute(
                    update(t)
                    .where(row)
                    .values(issuer=iss, subject=sub, name=ev.data.get("name"), state="active", version=v)
                )
            case "org.Member.ProfileRefreshed":
                email = ev.data.get("email")
                if email:  # a removed member's row gives way, as for an invitation
                    conn.execute(delete(t).where(t.c.email == email, t.c.state == "removed", t.c.id != ev.stream_id))
                    if (other := self._other(conn, email, ev.stream_id)) is not None:
                        log.warning("email of member %s not changed: member %s has it", ev.stream_id, other)
                        email = conn.execute(select(t.c.email).where(row)).scalar_one_or_none()
                values = {"email": email, "version": v}
                if not self._named(conn, ev.stream_id, ev.data.get("name")):
                    values["name"] = ev.data.get("name")
                conn.execute(update(t).where(row).values(**values))
            case "org.Member.DisplayNameChosen":
                d, name = org_member_names, ev.data.get("name")
                named = conn.execute(select(d.c.account_name).where(d.c.id == ev.stream_id)).first()
                if name:
                    if named is None:
                        current = conn.execute(select(t.c.name).where(row)).scalar_one_or_none()
                        conn.execute(insert(d).values(id=ev.stream_id, account_name=current))
                elif named is not None:
                    name = named.account_name
                    conn.execute(delete(d).where(d.c.id == ev.stream_id))
                if name or named is not None:  # else: nothing chosen, or erased
                    conn.execute(update(t).where(row).values(name=name, version=v))
            case "org.Member.Suspended":
                conn.execute(update(t).where(row).values(state="suspended", version=v))
            case "org.Member.Reactivated":
                conn.execute(update(t).where(row).values(state="active", version=v))
            case "org.Member.Removed":
                conn.execute(update(t).where(row).values(state="removed", version=v))


module.projection(MembersProjection())

MEMBERSHIP_POLICY_PROJECTION = "org.membership_policy"
org_membership_policy = Table(
    "org_membership_policy",
    MetaData(),
    Column("id", String(64), primary_key=True),
    Column("open", Boolean, nullable=False),
    Column("groups", JSON, nullable=False),
)


class MembershipPolicyProjection(Projection):
    name = MEMBERSHIP_POLICY_PROJECTION
    metadata = org_membership_policy.metadata
    event_types = frozenset({MembershipPolicy.PolicySet.TOPIC})

    def handle(self, conn, ev: StoredEvent) -> None:
        conn.execute(delete(org_membership_policy))
        conn.execute(
            insert(org_membership_policy).values(
                id=ev.stream_id, open=bool(ev.data["open"]), groups=list(ev.data["groups"])
            )
        )


module.projection(MembershipPolicyProjection())


# -- query ------------------------------------------------------------------------


def _member_rows(conn, include_removed: bool = False) -> list[MemberRow]:
    q = members_query().order_by(org_members.c.email, org_members.c.id)
    if not include_removed:
        q = q.where(org_members.c.state != "removed")
    return [MemberRow.model_validate(dict(r._mapping)) for r in conn.execute(q)]


@module.query(contract.membership_policy, permission=PERM_MEMBERS_READ, projections=(MEMBERSHIP_POLICY_PROJECTION,))
def membership_policy(ctx: QueryCtx, params: NoParams) -> MembershipPolicyRow:
    """Open membership (V3-D38): off unless an admin set it."""
    row = ctx.conn.execute(select(org_membership_policy)).first()
    if row is None:
        return MembershipPolicyRow(open=False, groups=[])
    return MembershipPolicyRow(open=bool(row.open), groups=list(row.groups))


@module.query(contract.list_members, permission=PERM_MEMBERS_READ)
def members(ctx: QueryCtx, params: MembersParams) -> list[MemberRow]:
    """Org members and pending invitations (erased members show null email and name)."""
    return _member_rows(ctx.conn, params.include_removed)


@module.query(contract.lookup, permission=AUTHENTICATED)
def lookup(ctx: QueryCtx, params: contract.LookupParams) -> list[contract.LookupRow]:
    """Names for pickers and mentions (V3-D45), open to everyone signed in: active members by
    display name and groups by name (never emails), a group's members, or names by id."""
    if params.ids is not None:
        return _lookup_ids(ctx, params)
    m = org_members
    like = f"%{params.text.lower()}%"
    out: list[contract.LookupRow] = []
    if "member" in params.kinds:
        q = select(m.c.id, m.c.name).where(m.c.state == "active", m.c.name.is_not(None))
        q = q.where(func.lower(m.c.name).like(like))
        if params.group is not None:
            ids = group_member_ids(ctx.conn, params.group)
            if not ids:
                return []
            q = q.where(m.c.id.in_(sorted(ids)))
        for row in ctx.conn.execute(q.order_by(func.lower(m.c.name)).limit(params.limit)):
            out.append(contract.LookupRow(kind="member", id=f"member:{row.id}", name=row.name))
    if "group" in params.kinds and params.group is None and len(out) < params.limit:
        names = sorted((n for n in _group_names(ctx.conn) if params.text.lower() in n.lower()), key=str.lower)
        for name in names[: params.limit - len(out)]:
            out.append(contract.LookupRow(kind="group", id=f"group:{name}", name=name))
    return out


def _group_names(conn: Any) -> set[str]:
    """Every group named in a relation: granted something, or nested in another group."""
    from tgzr.orgs.org.access.closure import access_memberships, access_tuples

    named = select(access_tuples.c.object_id.label("name")).where(access_tuples.c.object_type == "group")
    nested = select(access_memberships.c.us_id.label("name")).where(access_memberships.c.us_type == "group")
    return {str(n) for n in conn.execute(named.union(nested)).scalars()}


def _lookup_ids(ctx: QueryCtx, params: contract.LookupParams) -> list[contract.LookupRow]:
    """``org.lookup(ids=...)``: the names of those members and groups, in the order given."""
    ids = params.ids or []
    found: dict[str, contract.LookupRow] = {}
    members = [i.removeprefix("member:") for i in ids if i.startswith("member:")]
    if members and "member" in params.kinds:
        m = org_members
        q = select(m.c.id, m.c.name).where(m.c.id.in_(members), m.c.state == "active", m.c.name.is_not(None))
        for row in ctx.conn.execute(q):
            found[f"member:{row.id}"] = contract.LookupRow(kind="member", id=f"member:{row.id}", name=row.name)
    groups = [i.removeprefix("group:") for i in ids if i.startswith("group:")]
    if groups and "group" in params.kinds:
        known = _group_names(ctx.conn)
        for name in groups:
            if name in known:
                found[f"group:{name}"] = contract.LookupRow(kind="group", id=f"group:{name}", name=name)
    return [found[i] for i in ids if i in found]


# -- admin page (remote_ui) -------------------------------------------------------


@module.page("members", permission=PERM_MEMBERS_ADMIN)
def members_page(ctx: QueryCtx) -> dict[str, Any]:
    """Invite members (into groups, typing a new name creates one), suspend or remove them.
    Group memberships change on the Access page."""
    me = ctx.principal
    groups = sorted(_group_names(ctx.conn) | {"admins"})
    member = Member.TOPIC
    ui = RemoteUI()
    act = ui.actions

    ui.label("Members").classes("text-2xl")
    ui.markdown(
        "Who may use this org. An invited person becomes a member at their first "
        "sign-in, with the invited email verified by the identity provider."
    ).classes("opacity-70")

    with ui.column().classes("w-full gap-2").mark("members"):
        for m in _member_rows(ctx.conn):
            key = m.id
            is_me = (m.issuer, m.subject) == (me.issuer, me.subject)
            with ui.row().classes("w-full items-center gap-4 border-b py-2 no-wrap").mark(f"member-{key}"):
                with ui.column().classes("gap-0 min-w-48"):
                    ui.label(m.email or "(erased)").classes("font-medium")
                    if m.name and m.name != m.email:
                        account = f" (signs in as {m.account_name})" if m.named and m.account_name else ""
                        ui.label(m.name + account).classes("text-sm opacity-70")
                color = {"active": "positive", "invited": "info", "suspended": "warning"}.get(m.state, "grey")
                ui.chip(m.state, color=color).mark(f"state-{key}")
                if m.state == "invited" and m.groups:
                    ui.label("joins " + ", ".join(m.groups)).classes("grow opacity-70").mark(f"groups-{key}")
                else:
                    ui.space()
                if is_me:
                    ui.label("you").classes("opacity-70")
                    continue
                if m.state == "active":
                    ui.button(
                        icon="block",
                        color="warning",
                        on_click=[act.command(f"{member}.suspend", key), act.notify("Suspended"), act.reload()],
                    ).props("flat round").tooltip("Suspend").mark(f"suspend-{key}")
                elif m.state == "suspended":
                    ui.button(
                        icon="play_arrow",
                        on_click=[
                            act.command(f"{member}.reactivate", key),
                            act.notify("Reactivated"),
                            act.reload(),
                        ],
                    ).props("flat round").tooltip("Reactivate").mark(f"reactivate-{key}")
                ui.button(
                    icon="person_remove",
                    color="negative",
                    on_click=[act.command(f"{member}.remove", key), act.notify("Removed"), act.reload()],
                ).props("flat round").tooltip("Cancel the invitation" if m.state == "invited" else "Remove").mark(
                    f"remove-{key}"
                )

    with ui.card().classes("w-full").mark("invite"):
        ui.label("Invite").classes("text-lg")
        with ui.row().classes("w-full items-center gap-4 no-wrap"):
            ui.input("Email", placeholder="someone@example.com").mark("invite-email")
            # Typing a new name creates the group: it exists once the invitee signs in.
            ui.select(groups, value=[], multiple=True, label="Groups", new_value_mode="add-unique").classes(
                "grow"
            ).props("use-chips").tooltip("Pick groups, or type a new group name and press Enter").mark("invite-groups")
            ui.button(
                "Invite",
                icon="person_add",
                on_click=[
                    act.command(f"{member}.invite", values={"email": "invite-email", "groups": "invite-groups"}),
                    act.notify("Invited", type="positive"),
                    act.reload(),
                ],
            ).mark("invite-member")

    policy = ctx.conn.execute(select(org_membership_policy)).first()
    is_open, open_groups = (bool(policy.open), list(policy.groups)) if policy is not None else (False, [])
    with ui.card().classes("w-full").mark("open-membership"):
        ui.label("Open membership").classes("text-lg")
        ui.markdown(
            "With it on, any person of this org's identity provider who signs in with a verified email "
            "becomes a member, in these groups, without an invitation. For service and community orgs. "
            "A removed or suspended member stays out."
        ).classes("opacity-70")
        with ui.row().classes("w-full items-center gap-4 no-wrap"):
            ui.switch("Open", value=is_open).mark("open-membership-open")
            ui.select(
                sorted(set(groups) | set(open_groups)),
                value=open_groups,
                multiple=True,
                label="Groups for people who join",
                new_value_mode="add-unique",
            ).classes("grow").props("use-chips").tooltip("Pick groups, or type a new group name and press Enter").mark(
                "open-membership-groups"
            )
            ui.button(
                "Save",
                icon="save",
                on_click=[
                    act.command(
                        f"{MembershipPolicy.TOPIC}.set_policy",
                        values={"open": "open-membership-open", "groups": "open-membership-groups"},
                    ),
                    act.notify("Open membership saved", type="positive"),
                    act.reload(),
                ],
            ).mark("open-membership-save")
    return ui.dump()
