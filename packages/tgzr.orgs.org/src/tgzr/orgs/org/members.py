"""Org membership (D52): who may use the org.

Members are ``org.Member`` aggregates of the built-in ``org`` module
(:mod:`tgzr.orgs.org.builtin.members`). The ``org.members`` projection (table
``org_members``) is what authentication reads, through the in-memory
:class:`MemberBook`, and :class:`Membership` checks that a validated OIDC token
belongs to an active member:

* A bound member is found by (issuer, subject), never by email.
* The first sign-in claims an invitation by email, only when the provider
  says the email is verified. That sign-in binds (issuer, subject) through
  the ``activate`` command, dispatched as the org itself.
* With **open membership** (V3-D38, ``org.Membership``), a person with no
  invitation becomes a member at their first verified sign-in: the org runs
  ``invite`` (with the policy's groups) then ``activate``, as for an invitation.
* At activation the org writes the invitation's group memberships
  (``group:<id>#member@user:<iss>|<sub>``, V3-D84): the user subject is known only then.
  A removed member is not let in again this way: an admin invites them.
* Suspended members, removed members and strangers get :class:`NotAMember`
  (403, with the reason).
* An active member's name and verified email are re-read from the provider
  at most every ``refresh_every`` seconds (per member and process) and
  recorded with ``refresh_profile`` when they changed. This never blocks a
  sign-in: a failure is logged, and an email already held by another
  member, or not verified, keeps the stored one. The identity stays
  (issuer, subject).

The book reloads right after the projection applies a batch, and at most every
``ttl`` seconds otherwise (a projection run by another process).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import JSON, Column, Engine, Index, Integer, MetaData, String, Table, select
from sqlalchemy.exc import SQLAlchemyError
from tgzr.orgs.eventstore import ConcurrencyError, EventFilter
from tgzr.orgs.eventstore.schema import followers
from tgzr.orgs.org.auth import NotAMember, system_principal

if TYPE_CHECKING:
    from tgzr.orgs.org.bus import CommandBus

log = logging.getLogger(__name__)

MEMBERS_PROJECTION = "org.members"
MEMBER_TOPIC = "org.Member"
PERM_MEMBERS_READ = "org:members:read"
PERM_MEMBERS_ADMIN = "org:members:admin"
MEMBERS_ACTOR = "members"  # system_principal subject that binds identities

MemberState = Literal["invited", "active", "suspended", "removed"]

members_md = MetaData()
org_members = Table(
    "org_members",
    members_md,
    Column("id", String(64), primary_key=True),
    Column("email", String(320), nullable=True),  # lowercase; null once erased
    Column("issuer", String(500), nullable=True),
    Column("subject", String(255), nullable=True),
    Column("name", String(200), nullable=True),
    Column("groups", JSON, nullable=False),
    Column("state", String(16), nullable=False),
    Column("version", Integer, nullable=False),
    Index("ix_org_members_identity", "issuer", "subject", unique=True),
    Index("ix_org_members_email", "email", unique=True),
)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_verified(value: Any) -> bool:
    # Some providers send the string "true".
    return value is True or (isinstance(value, str) and value.lower() == "true")


@dataclass(frozen=True)
class MemberRecord:
    id: str
    email: str | None
    issuer: str | None
    subject: str | None
    name: str | None
    groups: tuple[str, ...]
    state: MemberState


class MemberBook:
    def __init__(self, engine: Engine | None = None, ttl: float = 1.0):
        self._engine = engine
        self._ttl = ttl
        self._lock = threading.Lock()
        self._position = -1
        self._checked_at = 0.0
        self._by_identity: dict[tuple[str, str], MemberRecord] = {}
        self._by_email: dict[str, MemberRecord] = {}
        # Bumped when a member record changes (not on every projection move): open SSE
        # streams re-check their principal at once (a removed member stops receiving).
        self.epoch = 0

    def changes(self) -> int:
        """The current :attr:`epoch` (refreshed first, at most every ``ttl`` seconds)."""
        self._maybe_refresh()
        return self.epoch

    # -- reading ------------------------------------------------------------

    def by_identity(self, issuer: str, subject: str) -> MemberRecord | None:
        self._maybe_refresh()
        return self._by_identity.get((issuer, subject))

    def by_email(self, email: str) -> MemberRecord | None:
        self._maybe_refresh()
        return self._by_email.get(normalize_email(email))

    def records(self) -> list[MemberRecord]:
        """Every bound member (a snapshot)."""
        self._maybe_refresh()
        return list(self._by_identity.values())

    @property
    def position(self) -> int:
        """Log position the snapshot reflects (-1: never loaded)."""
        return self._position

    # -- refreshing -----------------------------------------------------------

    def _maybe_refresh(self) -> None:
        if self._engine is None or time.monotonic() - self._checked_at < self._ttl:
            return
        self.refresh()

    def refresh(self, *_: object) -> None:
        """Reload from the projection if it moved forward (also the
        projection runner's ``on_advance`` listener)."""
        if self._engine is None or not self._lock.acquire(blocking=False):
            return
        try:
            self._checked_at = time.monotonic()
            self._reload()
        except SQLAlchemyError as e:
            log.debug("members: cannot read %s: %s", MEMBERS_PROJECTION, e)
        finally:
            self._lock.release()

    def _reload(self) -> None:
        assert self._engine is not None
        with self._engine.connect() as conn:
            pos = conn.execute(
                select(followers.c.position).where(followers.c.name == MEMBERS_PROJECTION)
            ).scalar_one_or_none()
            if pos is None or pos == self._position or pos < self._position:
                return  # unchanged, or rebuilding: keep the snapshot until it catches up
            rows = conn.execute(select(org_members)).all()
        by_identity, by_email = {}, {}
        for r in rows:
            rec = MemberRecord(r.id, r.email, r.issuer, r.subject, r.name, tuple(r.groups or ()), r.state)
            if r.issuer is not None and r.subject is not None:
                by_identity[(r.issuer, r.subject)] = rec
            if r.email:
                by_email[r.email] = rec
        if by_identity != self._by_identity or by_email != self._by_email:
            self.epoch += 1
        self._by_identity, self._by_email = by_identity, by_email
        self._position = pos


class Membership:
    """Checks that a token's identity is an active member (D52)."""

    def __init__(
        self,
        book: MemberBook,
        commands: CommandBus,
        refresh_every: float = 3600,
        access_settled: Callable[[int], bool] | None = None,
    ):
        """``access_settled(position)`` waits (bounded) until the access index has seen the
        log up to ``position``: the activating request then sees the member's groups."""
        self.book = book
        self._commands = commands
        self._access_settled = access_settled
        self.refresh_every = refresh_every
        self._refreshed_at: dict[str, float] = {}  # member id -> monotonic time
        self._refresh_lock = threading.Lock()

    def check_member(self, issuer: str, subject: str, profile: Callable[[], dict[str, Any]]) -> None:
        """``profile`` returns the claims holding ``email``, ``email_verified``
        and ``name`` (the token's, or UserInfo's); it is called for a first
        sign-in, and for a profile refresh at most every ``refresh_every``
        seconds per member."""
        rec = self.book.by_identity(issuer, subject)
        if rec is not None and rec.state != "removed":
            self._check_state(rec.state)
            self._maybe_refresh(rec, profile)
            return
        self._claim(issuer, subject, profile())

    def _maybe_refresh(self, rec: MemberRecord, profile: Callable[[], dict[str, Any]]) -> None:
        if self.refresh_every <= 0:
            return
        now = time.monotonic()
        with self._refresh_lock:
            last = self._refreshed_at.get(rec.id)
            if last is not None and now - last < self.refresh_every:
                return
            self._refreshed_at[rec.id] = now  # also on failure: no retry storm
        try:
            self.refresh_profile(rec, profile())
        except Exception as e:  # best effort: never blocks a sign-in
            log.warning("member %s: profile not refreshed: %s", rec.id, e)

    def refresh_profile(self, rec: MemberRecord, info: dict[str, Any]) -> bool:
        """Record the provider's name and verified email for ``rec`` when
        they differ from the stored ones. Returns whether anything changed."""
        from tgzr.orgs.org.builtin.members import RefreshProfile
        from tgzr.orgs.org.modules.api import CommandRejected

        raw_name = info.get("name")
        name = raw_name.strip()[:200] if isinstance(raw_name, str) and raw_name.strip() else rec.name
        raw_email = info.get("email")
        email = rec.email
        if isinstance(raw_email, str) and raw_email.strip() and is_verified(info.get("email_verified")):
            email = normalize_email(raw_email)
        if not name or not email or (name, email) == (rec.name, rec.email):
            return False
        who = system_principal(MEMBERS_ACTOR, (PERM_MEMBERS_ADMIN,))
        try:
            self._commands.execute(who, MEMBER_TOPIC, "refresh_profile", RefreshProfile(name=name, email=email), rec.id)
        except CommandRejected as e:
            if email == rec.email:
                raise
            log.warning("member %s: email %s not kept (%s); refreshing the name only", rec.id, email, e)
            if name == rec.name:
                return False
            self._commands.execute(
                who, MEMBER_TOPIC, "refresh_profile", RefreshProfile(name=name, email=rec.email), rec.id
            )
        log.info("member %s: profile refreshed from the identity provider", rec.id)
        return True

    @staticmethod
    def _check_state(state: str) -> None:
        if state == "active":
            return
        if state == "suspended":
            raise NotAMember("membership suspended")
        raise NotAMember("not a member of this org")

    def _claim(self, issuer: str, subject: str, info: dict[str, Any]) -> None:
        from tgzr.orgs.org.builtin.members import ActivateMember, Member
        from tgzr.orgs.org.modules.api import CommandRejected

        raw = info.get("email")
        if not isinstance(raw, str) or not raw.strip():
            raise NotAMember(
                "the identity provider gave no email for this account: sign out and sign in again so the "
                "'email' scope is granted, and check that the provider releases the email claim"
            )
        email = normalize_email(raw)
        if not is_verified(info.get("email_verified")):
            raise NotAMember(f"email {email} is not verified by the identity provider")
        member_id = self._invitation(email)
        if member_id is None:
            member_id = self._join(issuer, subject, email)
        name = info.get("name") if isinstance(info.get("name"), str) and info.get("name") else email
        who = system_principal(MEMBERS_ACTOR, (PERM_MEMBERS_ADMIN,))
        for _attempt in range(2):
            # The aggregate, not the book: the projection may lag behind a
            # binding made a moment ago (or by a concurrent first request).
            member = self._commands.store.load(Member, member_id)
            if member.state != "invited":
                if (member.issuer, member.subject) == (issuer, subject):
                    return self._check_state(member.state)
                raise NotAMember(f"{email} is not a member of this org: ask an org admin to invite {email}")
            try:
                self._commands.execute(
                    who,
                    MEMBER_TOPIC,
                    "activate",
                    ActivateMember(issuer=issuer, subject=subject, name=name[:200], email=email),
                    member_id,
                )
            except (ConcurrencyError, CommandRejected):
                continue  # another first request bound it meanwhile: re-read
            log.info("member %s activated by %s|%s", member_id, issuer, subject)
            self._join_groups(member_id, issuer, subject, list(member.groups))
            return
        raise NotAMember("membership could not be activated, retry")

    def _join_groups(self, member_id: str, issuer: str, subject: str, groups: list[str]) -> None:
        """Write the invitation's group memberships once the member's user subject is known
        (V3-D84). The grant is idempotent; it runs again when a removed member is invited again.
        Then wait for the access index to hold them, so the sign-in's own request (``/me``)
        sees the groups (read-your-writes, as a refused check waits)."""
        from tgzr.orgs.org.access.closure import principal_subjects

        user = principal_subjects(issuer=issuer, subject=subject)[0]
        who = system_principal(MEMBERS_ACTOR, ("access:admin",))
        position = 0
        for group in groups:
            obj = f"group:{group}"
            res = self._commands.execute(
                who, "access.Tuple", "grant", {"object": obj, "relation": "member", "subject": user}
            )
            position = max(position, res.position)
            log.info("member %s joined group %s", member_id, group)
        if position and self._access_settled is not None and not self._access_settled(position):
            log.info("member %s: the access index has not caught up with the group memberships yet", member_id)

    def _open_policy(self) -> tuple[bool, list[str]]:
        """The open-membership policy, read from the log (never stale)."""
        from tgzr.orgs.contract.builtins.org import MEMBERSHIP_POLICY_STREAM_ID
        from tgzr.orgs.eventstore import AggregateNotFound
        from tgzr.orgs.org.builtin.members import MembershipPolicy

        try:
            policy = self._commands.store.load(MembershipPolicy, MEMBERSHIP_POLICY_STREAM_ID)
        except AggregateNotFound:
            return False, []
        return bool(policy.open), list(policy.groups)

    def _join(self, issuer: str, subject: str, email: str) -> str:
        """Open membership (V3-D38): invite ``email`` with the policy's groups, as the org.
        Refused when the org is not open, or for a removed member (an admin invites them)."""
        from tgzr.orgs.contract.builtins.org import InviteMember
        from tgzr.orgs.org.modules.api import CommandRejected

        open_, groups = self._open_policy()
        if not open_:
            raise NotAMember(f"{email} is not a member of this org: ask an org admin to invite {email}")
        for rec in (self.book.by_identity(issuer, subject), self.book.by_email(email)):
            if rec is not None and rec.state == "removed":
                raise NotAMember(f"{email} was removed from this org: ask an org admin to invite {email} again")
        who = system_principal(MEMBERS_ACTOR, ("*",))  # the groups were checked when the policy was set
        try:
            res = self._commands.execute(who, MEMBER_TOPIC, "invite", InviteMember(email=email, groups=groups))
        except CommandRejected:
            # A concurrent first request invited them meanwhile: claim that invitation.
            found = self._invitation(email)
            if found is None:
                raise NotAMember("membership could not be created, retry") from None
            return found
        log.info("open membership: %s joined with groups %s", email, ", ".join(groups) or "(none)")
        return str(res.aggregate_id)

    def _invitation(self, email: str) -> str | None:
        """Id of the member invited with ``email`` (or bound already). From
        the book; from the log itself when the book is behind it (the
        projection lags, or does not run at all, e.g. in the CLI)."""
        rec = self.book.by_email(email)
        if rec is not None:
            return None if rec.state == "removed" else rec.id
        store = self._commands.store
        if self.book.position >= store.max_position():
            return None
        topics = ("org.Member.Invited", "org.Member.ProfileRefreshed", "org.Member.Removed")
        flt = EventFilter(event_types=frozenset(topics))
        found: str | None = None
        after = 0
        while batch := store.read(after=after, limit=500, filter=flt):
            for ev in batch:
                if ev.event_type == topics[2]:
                    if ev.stream_id == found:
                        found = None
                elif ev.data.get("email") == email:
                    found = ev.stream_id
                elif ev.stream_id == found:  # its email changed (refresh)
                    found = None
            after = batch[-1].position
        return found


def group_member_ids(conn: Any, group: str) -> set[str]:
    """The active members of ``group`` (V3-D45): direct and through nested groups. The access
    memberships index holds edges (member -> userset); this walks them backwards from the
    group, as the subject sets walk them forwards. People are ``user:<issuer>|<subject>``."""
    from sqlalchemy import and_, or_, select
    from tgzr.orgs.org.access.closure import access_memberships as am

    seen: set[str] = set()
    frontier = {f"group:{group}#member"}
    while frontier:
        found = set(conn.execute(select(am.c.member).where(am.c.userset.in_(sorted(frontier)))).scalars())
        frontier = {f for f in found - seen if "#" in f}  # usersets: their own members next
        seen |= found
    pairs = [s.removeprefix("user:").split("|", 1) for s in seen if s.startswith("user:")]
    pairs = [p for p in pairs if len(p) == 2]
    if not pairs:
        return set()
    m = org_members
    q = select(m.c.id).where(
        m.c.state == "active", or_(*(and_(m.c.issuer == iss, m.c.subject == sub) for iss, sub in pairs))
    )
    return set(conn.execute(q).scalars())
