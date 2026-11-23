"""Built-in ``org`` module: org membership (D52).

Each member is an ``org.Member`` aggregate: invited by email with roles, then
activated by their first sign-in, which binds (issuer, subject). See
:mod:`tgzr.orgs.org.members` for how authentication uses it.

* ``invite``, ``set_roles``, ``suspend``, ``reactivate``, ``remove`` need
  ``org:members:admin``. A caller may only grant, change or act on roles
  whose permissions they hold themselves (as for roles and API tokens), and
  may not suspend or remove their own membership.
* ``activate`` and ``refresh_profile`` are refused to anyone but the org
  itself: the first sign-in binds the member, and later sign-ins keep the
  name and the (verified) email in step with the identity provider.
* Emails and names are personal data (data subject: the member).
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, insert, select, update
from tgzr.libs.nice.tools.remote_ui import RemoteUI
from tgzr.orgs.org.auth import _grants
from tgzr.orgs.org.builtin.roles import _check_cap, _split, module
from tgzr.orgs.org.members import (
    MEMBERS_ACTOR,
    MEMBERS_PROJECTION,
    PERM_MEMBERS_ADMIN,
    PERM_MEMBERS_READ,
    members_md,
    normalize_email,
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
    StoredEvent,
    event,
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")


class Member(OrgAggregate):
    TOPIC = "org.Member"

    class Invited(OrgAggregate.Created):
        TOPIC = "org.Member.Invited"
        PERSONAL_FIELDS = ("email",)
        email: str
        roles: list[str]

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

    class RolesSet(OrgAggregate.Event):
        TOPIC = "org.Member.RolesSet"
        roles: list[str]

    class Suspended(OrgAggregate.Event):
        TOPIC = "org.Member.Suspended"

    class Reactivated(OrgAggregate.Event):
        TOPIC = "org.Member.Reactivated"

    class Removed(OrgAggregate.Event):
        TOPIC = "org.Member.Removed"

    @event(Invited)
    def __init__(self, email: str, roles: list[str]) -> None:
        self.email = email
        self.roles = list(roles)
        self.state = "invited"
        self.issuer: str | None = None
        self.subject: str | None = None
        self.name: str | None = None

    @event(Activated)
    def _activate(self, issuer: str, subject: str, name: str, email: str) -> None:
        self.issuer, self.subject, self.name = issuer, subject, name
        self.state = "active"

    @event(ProfileRefreshed)
    def _refresh_profile(self, name: str, email: str) -> None:
        self.name, self.email = name, email

    @event(RolesSet)
    def _set_roles(self, roles: list[str]) -> None:
        self.roles = list(roles)

    @event(Suspended)
    def _suspend(self) -> None:
        self.state = "suspended"

    @event(Reactivated)
    def _reactivate(self) -> None:
        self.state = "active"

    @event(Removed)
    def _remove(self) -> None:
        self.state = "removed"


module.aggregate(Member, read_permission=PERM_MEMBERS_READ)


# -- commands ---------------------------------------------------------------------


class _Roles(BaseModel):
    roles: list[str] = Field(default_factory=list)

    @field_validator("roles", mode="before")
    @classmethod
    def split_roles(cls, v: Any) -> Any:
        return _split(v)


class InviteMember(_Roles):
    email: str = Field(min_length=3, max_length=320)


class SetMemberRoles(_Roles):
    pass


class ActivateMember(BaseModel):
    issuer: str = Field(min_length=1, max_length=500)
    subject: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


class RefreshProfile(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)


def _only_the_org(ctx: CommandCtx, what: str) -> None:
    p = ctx.principal
    if not (p.issuer == "org" and p.subject == MEMBERS_ACTOR and "system" in p.roles):
        raise CommandRejected(f"only the org {what}")


def _check_roles(ctx: CommandCtx, roles: list[str]) -> list[str]:
    out = list(dict.fromkeys(r.strip() for r in roles if r.strip()))
    book = ctx.module.org.roles
    unknown = [r for r in out if r not in book.snapshot()]
    if unknown:
        raise CommandRejected(f"unknown role(s): {', '.join(unknown)}")
    _check_cap(ctx, sorted(book.permissions_for(out)))
    return out


def _check_cap_on(ctx: CommandCtx, member: Member) -> None:
    """The caller must hold the permissions of the member's current roles."""
    _check_cap(ctx, sorted(ctx.module.org.roles.permissions_for(member.roles)))


def _not_self(ctx: CommandCtx, member: Member, what: str) -> None:
    p = ctx.principal
    if member.issuer is not None and (member.issuer, member.subject) == (p.issuer, p.subject):
        raise CommandRejected(f"you cannot {what} your own membership")


def _not_removed(member: Member) -> None:
    if member.state == "removed":
        raise CommandRejected("this member was removed: invite them again")


def live_emails(ctx: CommandCtx) -> dict[str, str]:
    """Email -> member id of the members not removed, read from the log
    (the projection may lag, or not run at all, e.g. in the CLI)."""
    topics = {Member.Invited.TOPIC, Member.ProfileRefreshed.TOPIC, Member.Removed.TOPIC}
    flt = EventFilter(event_types=frozenset(topics))
    emails: dict[str, str] = {}
    after = 0
    while batch := ctx.module.read_events(after=after, limit=500, filter=flt):
        for ev in batch:
            if ev.event_type == Member.Removed.TOPIC:
                emails.pop(ev.aggregate_id, None)
            elif ev.data.get("email"):  # None once erased
                emails[ev.aggregate_id] = ev.data["email"]
        after = batch[-1].position
    return {e: mid for mid, e in emails.items()}


@module.command(Member, "invite", permission=PERM_MEMBERS_ADMIN, creates=True)
def invite(ctx: CommandCtx, payload: InviteMember) -> Member:
    """Invite someone by email. Their first sign-in with that (verified) email activates the membership."""
    email = normalize_email(payload.email)
    if not EMAIL_RE.match(email):
        raise CommandRejected(f"invalid email: {payload.email!r}")
    roles = _check_roles(ctx, payload.roles)
    if email in live_emails(ctx):
        raise CommandRejected(f"{email} is already a member (or invited)")
    return Member(email=email, roles=roles)


@module.command(Member, "set_roles", permission=PERM_MEMBERS_ADMIN)
def set_roles(ctx: CommandCtx, member: Member, payload: SetMemberRoles) -> None:
    """Replace a member's org roles."""
    _not_removed(member)
    _check_cap_on(ctx, member)
    roles = _check_roles(ctx, payload.roles)
    if roles != member.roles:
        member._set_roles(roles)


@module.command(Member, "suspend", permission=PERM_MEMBERS_ADMIN)
def suspend(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """Refuse the member's requests until reactivated (API tokens are separate)."""
    _not_removed(member)
    _check_cap_on(ctx, member)
    _not_self(ctx, member, "suspend")
    if member.state == "invited":
        raise CommandRejected("this member has not signed in yet: remove the invitation instead")
    if member.state != "suspended":
        member._suspend()


@module.command(Member, "reactivate", permission=PERM_MEMBERS_ADMIN)
def reactivate(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """Lift a suspension."""
    _not_removed(member)
    _check_cap_on(ctx, member)
    if member.state == "suspended":
        member._reactivate()


@module.command(Member, "remove", permission=PERM_MEMBERS_ADMIN)
def remove(ctx: CommandCtx, member: Member, payload: NoPayload) -> None:
    """End the membership (or cancel an invitation). The person can be invited again."""
    _check_cap_on(ctx, member)
    _not_self(ctx, member, "remove")
    if member.state != "removed":
        member._remove()


@module.command(Member, "activate", permission=PERM_MEMBERS_ADMIN)
def activate(ctx: CommandCtx, member: Member, payload: ActivateMember) -> None:
    """Recorded by the org at the member's first sign-in; refused for any other caller."""
    _only_the_org(ctx, "activates a membership, at the member's first sign-in")
    if member.state != "invited":
        raise CommandRejected("this membership is already active")
    if normalize_email(payload.email) != member.email:
        raise CommandRejected("the email does not match the invitation")
    member._activate(payload.issuer, payload.subject, payload.name, normalize_email(payload.email))


@module.command(Member, "refresh_profile", permission=PERM_MEMBERS_ADMIN)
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
        holder = live_emails(ctx).get(email)
        if holder is not None and holder != str(member.id):
            raise CommandRejected(f"{email} belongs to another member")
    member._refresh_profile(payload.name, email)


# -- projection -------------------------------------------------------------------


class MembersProjection(Projection):
    name = MEMBERS_PROJECTION
    metadata = members_md
    holds_personal_data = True

    def handle(self, conn, ev: StoredEvent) -> None:
        t = org_members
        row = t.c.id == ev.aggregate_id
        v = ev.aggregate_version
        match ev.event_type:
            case "org.Member.Invited":
                email = ev.data.get("email")
                if email:  # a removed member's row gives way to the new invitation
                    conn.execute(delete(t).where(t.c.email == email, t.c.state == "removed"))
                conn.execute(
                    insert(t).values(
                        id=ev.aggregate_id,
                        email=email,
                        issuer=None,
                        subject=None,
                        name=None,
                        roles=list(ev.data["roles"]),
                        state="invited",
                        version=v,
                    )
                )
            case "org.Member.Activated":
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
                    conn.execute(delete(t).where(t.c.email == email, t.c.state == "removed", t.c.id != ev.aggregate_id))
                conn.execute(update(t).where(row).values(name=ev.data.get("name"), email=email, version=v))
            case "org.Member.RolesSet":
                conn.execute(update(t).where(row).values(roles=list(ev.data["roles"]), version=v))
            case "org.Member.Suspended":
                conn.execute(update(t).where(row).values(state="suspended", version=v))
            case "org.Member.Reactivated":
                conn.execute(update(t).where(row).values(state="active", version=v))
            case "org.Member.Removed":
                conn.execute(update(t).where(row).values(state="removed", version=v))


module.projection(MembersProjection())


# -- query ------------------------------------------------------------------------


class MemberRow(BaseModel):
    id: str
    email: str | None
    name: str | None
    issuer: str | None
    subject: str | None
    roles: list[str]
    state: str
    version: int


class MembersParams(BaseModel):
    include_removed: bool = False


def _member_rows(conn, include_removed: bool = False) -> list[MemberRow]:
    q = select(org_members).order_by(org_members.c.email, org_members.c.id)
    if not include_removed:
        q = q.where(org_members.c.state != "removed")
    return [MemberRow.model_validate(dict(r._mapping)) for r in conn.execute(q)]


@module.query("members", permission=PERM_MEMBERS_READ)
def members(ctx: QueryCtx, params: MembersParams) -> list[MemberRow]:
    """Org members and pending invitations (erased members show null email and name)."""
    return _member_rows(ctx.conn, params.include_removed)


# -- admin page (remote_ui) -------------------------------------------------------


@module.page("members", permission=PERM_MEMBERS_ADMIN)
def members_page(ctx: QueryCtx) -> dict[str, Any]:
    """Invite members, change their roles, suspend or remove them."""
    org = ctx.module.org
    me = ctx.principal
    roles = org.roles.known()
    base = f"/aggregates/{Member.TOPIC}"
    ui = RemoteUI()
    act = ui.actions

    ui.label("Members").classes("text-2xl")
    ui.markdown(
        "Who may use this org, and with which roles. An invited person becomes a member at their first "
        "sign-in, with the invited email verified by the identity provider."
    ).classes("opacity-70")

    with ui.column().classes("w-full gap-2").mark("members"):
        for m in _member_rows(ctx.conn):
            key = m.id
            mine = all(_grants(me.permissions, p) for p in org.roles.permissions_for(m.roles))
            is_me = (m.issuer, m.subject) == (me.issuer, me.subject)
            with ui.row().classes("w-full items-center gap-4 border-b py-2 no-wrap").mark(f"member-{key}"):
                with ui.column().classes("gap-0 min-w-48"):
                    ui.label(m.email or "(erased)").classes("font-medium")
                    if m.name and m.name != m.email:
                        ui.label(m.name).classes("text-sm opacity-70")
                color = {"active": "positive", "invited": "info", "suspended": "warning"}.get(m.state, "grey")
                ui.chip(m.state, color=color).mark(f"state-{key}")
                roles_marker = f"roles-{key}"
                ui.select(sorted(set(roles) | set(m.roles)), value=list(m.roles), multiple=True, label="Roles").classes(
                    "grow"
                ).props("use-chips" + ("" if mine else " disable")).mark(roles_marker)
                if not mine:
                    ui.label("beyond your permissions").classes("opacity-70")
                    continue
                ui.button(
                    icon="save",
                    on_click=[
                        act.post(f"{base}/{key}/commands/set_roles", values={"roles": roles_marker}),
                        act.notify("Roles saved", type="positive"),
                        act.reload(),
                    ],
                ).props("flat round").tooltip("Save roles").mark(f"save-{key}")
                if is_me:
                    ui.label("you").classes("opacity-70")
                    continue
                if m.state == "active":
                    ui.button(
                        icon="block",
                        color="warning",
                        on_click=[act.post(f"{base}/{key}/commands/suspend"), act.notify("Suspended"), act.reload()],
                    ).props("flat round").tooltip("Suspend").mark(f"suspend-{key}")
                elif m.state == "suspended":
                    ui.button(
                        icon="play_arrow",
                        on_click=[
                            act.post(f"{base}/{key}/commands/reactivate"),
                            act.notify("Reactivated"),
                            act.reload(),
                        ],
                    ).props("flat round").tooltip("Reactivate").mark(f"reactivate-{key}")
                ui.button(
                    icon="person_remove",
                    color="negative",
                    on_click=[act.post(f"{base}/{key}/commands/remove"), act.notify("Removed"), act.reload()],
                ).props("flat round").tooltip("Cancel the invitation" if m.state == "invited" else "Remove").mark(
                    f"remove-{key}"
                )

    with ui.card().classes("w-full").mark("invite"):
        ui.label("Invite").classes("text-lg")
        with ui.row().classes("w-full items-center gap-4 no-wrap"):
            ui.input("Email", placeholder="someone@example.com").mark("invite-email")
            ui.select(roles, value=["member"] if "member" in roles else [], multiple=True, label="Roles").classes(
                "grow"
            ).props("use-chips").mark("invite-roles")
            ui.button(
                "Invite",
                icon="person_add",
                on_click=[
                    act.post(f"{base}/commands/invite", values={"email": "invite-email", "roles": "invite-roles"}),
                    act.notify("Invited", type="positive"),
                    act.reload(),
                ],
            ).mark("invite-member")
    return ui.dump()
