"""Built-in ``links`` module: links between orgs (cross-org.md, V3-D25).

- ``links.Link`` (stream id = the link id, the same on both sides): Requested
  (outgoing or incoming), Accepted (target side, with the grants and the
  tuples they write), Established (requesting side), Refused, Revoked,
  MembersSynced (target side: a shared group's current members).
- ``links.Policy`` (one stream): the auto-accept policy.
- Projection ``links.links``: ``links_links`` (one row per link) and
  ``links_derived_members (link_id, remote_group, subject)``, updated in one
  transaction, so a revocation drops the derived members with the link.
- The link's tuples (relations to ``org:link:<id>`` and the derived groups'
  ``group:<local>#member@org:link:<id>#<remote>``) are applied by the access
  closure index from ``Link.Accepted`` / ``Link.Revoked`` (the same events).

Peer calls (HTTP, :class:`LinkService`) are made by the org's ``/links``
routes, never inside a command. :class:`LinkBook` is what authentication reads:
established links by the peer's client subject (the linked org's principal)
and derived members by identity.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import JSON, Column, Engine, Index, Integer, MetaData, String, Table, delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import links as contract
from tgzr.orgs.contract.builtins.links import (
    POLICY_STREAM_ID,
    AcceptLink,
    DerivedMemberRow,
    Grants,
    IncomingRequest,
    LinkRow,
    LinkStatus,
    RecordEstablished,
    RecordIncoming,
    RecordOutgoing,
    RecordPeerRevoked,
    RefuseLink,
    RequestLink,
    RevokeLink,
    SetLinkPolicy,
    SharedMembers,
    SyncMembers,
    link_tuples,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.org.access import AccessModelError, make_tuple
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, Projection, QueryCtx, event
from tgzr.orgs.org.projections import projection_positions

log = logging.getLogger(__name__)

NAMESPACE = "links"
PERM_ADMIN = "links:admin"  # request, accept, refuse, revoke, set the policy
PERM_READ = "links:read"
PERM_SYSTEM = "links:system"  # the org itself (records what peers tell it)
LINKS_PROJECTION = "links.links"

module = Module(
    namespace=NAMESPACE,
    version="1.0.0",
    publisher="tgzr.orgs.org",
    description="Links between orgs: handshake, derived membership, revocation (built in)",
    permissions={
        PERM_ADMIN: {"org": "admin"},
        PERM_READ: {"org": "admin"},
    },
)

# -- aggregates --------------------------------------------------------------------------------


class Link(OrgAggregate):
    TOPIC = "links.Link"
    direction: str = ""
    state: str = ""  # pending, established, refused, revoked
    peer_url: str = ""
    peer_issuer: str = ""
    peer_subject: str | None = None
    shared_groups: list[str] = []  # noqa: RUF012 - replaced, never mutated
    connections: list[str] = []  # noqa: RUF012
    grants: dict[str, Any] = {}  # noqa: RUF012
    tuples: list[str] = []  # noqa: RUF012
    members: dict[str, list[str]] = {}  # noqa: RUF012

    Requested = contract.LinkRequested
    Accepted = contract.LinkAccepted
    Established = contract.LinkEstablished
    Refused = contract.LinkRefused
    Revoked = contract.LinkRevoked
    MembersSynced = contract.LinkMembersSynced

    @event(Requested)
    def _requested(
        self,
        direction: str,
        peer_url: str,
        peer_issuer: str,
        peer_name: str = "",
        peer_subject: str | None = None,
        message: str = "",
        shared_groups: list[str] | None = None,
        connections: list[str] | None = None,
        requested_by: str = "",
    ) -> None:
        self.direction = direction
        self.state = "pending"
        self.peer_url = peer_url
        self.peer_issuer = peer_issuer
        self.peer_subject = peer_subject
        self.shared_groups = list(shared_groups or [])
        self.connections = list(connections or [])
        self.grants, self.tuples, self.members = {}, [], {}

    @event(Accepted)
    def _accepted(self, grants: Any, tuples: list[str], auto: bool = False) -> None:
        self.state = "established"
        self.grants = _dump(grants)
        self.tuples = list(tuples)

    @event(Established)
    def _established(self, peer_subject: str, grants: Any, peer_name: str = "") -> None:
        self.state = "established"
        self.peer_subject = peer_subject
        self.grants = _dump(grants)

    @event(Refused)
    def _refused(self, reason: str = "") -> None:
        self.state = "refused"

    @event(Revoked)
    def _revoked(self, by: str, reason: str = "", tuples: list[str] | None = None) -> None:
        self.state = "revoked"
        self.tuples = []
        self.members = {}

    @event(MembersSynced)
    def _synced(self, remote_group: str, subjects: list[str]) -> None:
        self.members = {**self.members, remote_group: sorted(subjects)}


class Policy(OrgAggregate):
    TOPIC = "links.Policy"

    Set = contract.PolicySet

    @event(Set)
    def _set(self, auto_accept: list[str], default_grants: Any) -> None:
        self.auto_accept = list(auto_accept)


module.aggregate(Link, read_permission=PERM_READ)
module.aggregate(Policy, read_permission=PERM_READ)


def _dump(grants: Any) -> dict[str, Any]:
    return Grants.model_validate(grants).model_dump(mode="json") if grants else Grants().model_dump(mode="json")


def _load(ctx: CommandCtx, cls: Any, stream_id: str) -> Any:
    try:
        return ctx.load(cls, stream_id)
    except AggregateNotFound:
        return cls.blank(stream_id)


def _remote_groups(grants: dict[str, Any]) -> set[str]:
    return {d["remote_group"] for d in grants.get("derived_membership") or []}


# -- commands ------------------------------------------------------------------------------------


@module.command(contract.record_outgoing, aggregate=Link, permission=PERM_SYSTEM)
def record_outgoing(ctx: CommandCtx, payload: RecordOutgoing) -> Link:
    """Record this org's request before it is sent (its admin approved the shared groups)."""
    link = _load(ctx, Link, payload.link_id)
    if link.state:
        raise CommandRejected(f"link {payload.link_id} already exists")
    link._requested(
        direction="outgoing",
        peer_url=payload.target_url,
        peer_issuer=payload.peer_issuer,
        peer_name=payload.peer_name,
        message=payload.message,
        shared_groups=payload.shared_groups,
        connections=payload.connections,
        requested_by=ctx.principal.actor,
    )
    return link


@module.command(contract.record_incoming, aggregate=Link, permission=PERM_SYSTEM)
def record_incoming(ctx: CommandCtx, payload: RecordIncoming) -> Link:
    """Record a request another org sent (pending until accepted or refused)."""
    link = _load(ctx, Link, payload.link_id)
    if link.state:
        if link.direction == "incoming" and link.peer_subject == payload.peer_subject and link.state == "pending":
            return link  # the requester retried
        raise CommandRejected(f"link {payload.link_id} already exists")
    link._requested(
        direction="incoming",
        peer_url=payload.requester_url,
        peer_issuer=payload.peer_issuer,
        peer_name=payload.requester_name,
        peer_subject=payload.peer_subject,
        message=payload.message,
        shared_groups=payload.shared_groups,
        connections=payload.connections,
    )
    return link


def check_grants(ctx: CommandCtx, link: Link, grants: Grants) -> list[str]:
    """Refuse grants the request does not allow; the link's tuples."""
    for d in grants.derived_membership:
        if d.remote_group not in link.shared_groups:
            raise CommandRejected(
                f"{link.peer_url} did not agree to share the members of its group {d.remote_group!r} "
                f"(shared: {', '.join(link.shared_groups) or 'none'})"
            )
    for c in grants.connections:
        if c.for_app not in link.connections:
            raise CommandRejected(f"{link.peer_url} did not ask for a service connection for {c.for_app!r}")
    tuples = link_tuples(link.id, grants)
    org = ctx.module.org
    for text in tuples:
        obj, _, rest = text.partition("#")
        relation, _, subject = rest.partition("@")
        try:
            org.access_model.validate_tuple(make_tuple(obj, relation, subject))
        except (AccessModelError, ValueError) as e:
            raise CommandRejected(f"{text}: {e}") from None
    return tuples


@module.command(contract.accept, aggregate=Link, permission=PERM_ADMIN)
def accept(ctx: CommandCtx, link: Link, payload: AcceptLink) -> None:
    """Accept an incoming request: the requesting org gets these grants."""
    if link.direction != "incoming" or link.state != "pending":
        raise CommandRejected(f"only a pending incoming request can be accepted (this link is {link.state})")
    grants = Grants.model_validate(payload.model_dump())
    tuples = check_grants(ctx, link, grants)
    link._accepted(grants=grants.model_dump(mode="json"), tuples=tuples, auto=ctx.principal.kind == "system")


@module.command(contract.refuse, aggregate=Link, permission=PERM_ADMIN)
def refuse(ctx: CommandCtx, link: Link, payload: RefuseLink) -> None:
    told_by_peer = link.direction == "outgoing" and ctx.principal.kind == "system"  # the target refused
    if link.state != "pending" or (link.direction != "incoming" and not told_by_peer):
        raise CommandRejected(f"only a pending incoming request can be refused (this link is {link.state})")
    link._refused(reason=payload.reason)


@module.command(contract.revoke, aggregate=Link, permission=PERM_ADMIN)
def revoke(ctx: CommandCtx, link: Link, payload: RevokeLink) -> None:
    """Unlink: the link's tuples, derived members and connections go in this event's transaction."""
    if link.state in ("revoked", "refused"):
        return
    link._revoked(by="local", reason=payload.reason, tuples=list(link.tuples))


@module.command(contract.record_established, aggregate=Link, permission=PERM_SYSTEM)
def record_established(ctx: CommandCtx, link: Link, payload: RecordEstablished) -> None:
    """The target org accepted (told by it, then confirmed by asking it)."""
    if link.direction != "outgoing":
        raise CommandRejected("only an outgoing link is established by its peer")
    if link.state == "established":
        return
    if link.state != "pending":
        raise CommandRejected(f"the link is {link.state}")
    link._established(peer_subject=payload.peer_subject, peer_name=payload.peer_name, grants=payload.grants)


@module.command(contract.record_peer_revoked, aggregate=Link, permission=PERM_SYSTEM)
def record_peer_revoked(ctx: CommandCtx, link: Link, payload: RecordPeerRevoked) -> None:
    if link.state in ("revoked", "refused"):
        return
    link._revoked(by="peer", reason=payload.reason, tuples=list(link.tuples))


@module.command(contract.sync_members, aggregate=Link, permission=PERM_SYSTEM)
def sync_members(ctx: CommandCtx, link: Link, payload: SyncMembers) -> None:
    """Record a shared group's members (only when they changed)."""
    if link.direction != "incoming" or link.state != "established":
        raise CommandRejected("members are synced for an established incoming link only")
    if payload.remote_group not in _remote_groups(link.grants):
        raise CommandRejected(f"group {payload.remote_group!r} is not derived by this link")
    subjects = sorted(set(payload.subjects))
    if link.members.get(payload.remote_group) != subjects:
        link._synced(remote_group=payload.remote_group, subjects=subjects)


@module.command(contract.set_policy, aggregate=Policy, permission=PERM_ADMIN)
def set_policy(ctx: CommandCtx, payload: SetLinkPolicy) -> Policy:
    """Which orgs' requests are accepted at once, and with which grants."""
    policy = _load(ctx, Policy, POLICY_STREAM_ID)
    policy._set(auto_accept=payload.auto_accept, default_grants=payload.default_grants.model_dump(mode="json"))
    return policy


# -- projection ---------------------------------------------------------------------------------

links_md = MetaData()
links_links = Table(
    "links_links",
    links_md,
    Column("id", String(64), primary_key=True),
    Column("direction", String(16), nullable=False),
    Column("state", String(16), nullable=False),
    Column("peer_url", String(500), nullable=False),
    Column("peer_name", String(200), nullable=False),
    Column("peer_issuer", String(500), nullable=False),
    Column("peer_subject", String(255), nullable=True),
    Column("message", String(2000), nullable=False),
    Column("shared_groups", JSON, nullable=False),
    Column("connections", JSON, nullable=False),
    Column("grants", JSON, nullable=False),
    Column("reason", String(2000), nullable=False),
    Column("version", Integer, nullable=False),
    Index("ix_links_links_peer", "peer_issuer", "peer_subject"),
)
links_derived_members = Table(
    "links_derived_members",
    links_md,
    Column("link_id", String(64), primary_key=True),
    Column("remote_group", String(100), primary_key=True),
    Column("subject", String(600), primary_key=True),  # <issuer>|<subject>
    Index("ix_links_derived_members_subject", "subject"),
)
links_policy = Table(
    "links_policy",
    links_md,
    Column("id", String(64), primary_key=True),
    Column("auto_accept", JSON, nullable=False),
    Column("default_grants", JSON, nullable=False),
)


class LinksProjection(Projection):
    name = LINKS_PROJECTION
    metadata = links_md
    event_types = frozenset(
        {
            Link.Requested.TOPIC,
            Link.Accepted.TOPIC,
            Link.Established.TOPIC,
            Link.Refused.TOPIC,
            Link.Revoked.TOPIC,
            Link.MembersSynced.TOPIC,
            Policy.Set.TOPIC,
        }
    )

    def handle(self, conn, ev) -> None:
        t, m = links_links, links_derived_members
        lid, d, v = ev.aggregate_id, ev.data, ev.aggregate_version
        row = t.c.id == lid
        match ev.event_type:
            case "links.Link.Requested":
                conn.execute(
                    insert(t).values(
                        id=lid,
                        direction=d["direction"],
                        state="pending",
                        peer_url=d["peer_url"],
                        peer_name=d.get("peer_name") or "",
                        peer_issuer=d["peer_issuer"],
                        peer_subject=d.get("peer_subject"),
                        message=d.get("message") or "",
                        shared_groups=list(d.get("shared_groups") or []),
                        connections=list(d.get("connections") or []),
                        grants=Grants().model_dump(mode="json"),
                        reason="",
                        version=v,
                    )
                )
            case "links.Link.Accepted":
                conn.execute(update(t).where(row).values(state="established", grants=_dump(d["grants"]), version=v))
            case "links.Link.Established":
                values: dict[str, Any] = {
                    "state": "established",
                    "grants": _dump(d["grants"]),
                    "peer_subject": d["peer_subject"],
                    "version": v,
                }
                if d.get("peer_name"):
                    values["peer_name"] = d["peer_name"]
                conn.execute(update(t).where(row).values(**values))
            case "links.Link.Refused":
                conn.execute(update(t).where(row).values(state="refused", reason=d.get("reason") or "", version=v))
            case "links.Link.Revoked":
                conn.execute(update(t).where(row).values(state="revoked", reason=d.get("reason") or "", version=v))
                conn.execute(delete(m).where(m.c.link_id == lid))
            case "links.Link.MembersSynced":
                group = d["remote_group"]
                conn.execute(delete(m).where(m.c.link_id == lid, m.c.remote_group == group))
                subjects = sorted(set(d.get("subjects") or []))
                if subjects:
                    conn.execute(insert(m), [{"link_id": lid, "remote_group": group, "subject": s} for s in subjects])
                conn.execute(update(t).where(row).values(version=v))
            case "links.Policy.Set":
                p = links_policy
                conn.execute(delete(p))
                conn.execute(
                    insert(p).values(
                        id=lid, auto_accept=list(d["auto_accept"]), default_grants=_dump(d["default_grants"])
                    )
                )


module.projection(LinksProjection())


def _row(r: Any) -> LinkRow:
    return LinkRow(
        id=r.id,
        direction=r.direction,
        state=r.state,
        peer_url=r.peer_url,
        peer_name=r.peer_name,
        peer_issuer=r.peer_issuer,
        peer_subject=r.peer_subject,
        message=r.message,
        shared_groups=list(r.shared_groups or []),
        connections=list(r.connections or []),
        grants=Grants.model_validate(r.grants or {}),
        reason=r.reason,
    )


@module.query(contract.links, permission=PERM_READ, projections=(LINKS_PROJECTION,))
def links_query(ctx: QueryCtx, params: NoParams) -> list[LinkRow]:
    """Every link of this org, both directions."""
    return [_row(r) for r in ctx.conn.execute(select(links_links).order_by(links_links.c.peer_url)).all()]


@module.query(contract.policy, permission=PERM_READ, projections=(LINKS_PROJECTION,))
def policy_query(ctx: QueryCtx, params: NoParams) -> SetLinkPolicy:
    r = ctx.conn.execute(select(links_policy)).first()
    if r is None:
        return SetLinkPolicy()
    return SetLinkPolicy(auto_accept=list(r.auto_accept), default_grants=Grants.model_validate(r.default_grants))


@module.query(contract.derived_members, permission=PERM_READ, projections=(LINKS_PROJECTION,))
def derived_members_query(ctx: QueryCtx, params: NoParams) -> list[DerivedMemberRow]:
    m = links_derived_members
    rows = ctx.conn.execute(select(m).order_by(m.c.link_id, m.c.remote_group, m.c.subject)).all()
    return [DerivedMemberRow(link_id=r.link_id, remote_group=r.remote_group, subject=r.subject) for r in rows]


# -- what authentication reads ------------------------------------------------------------------


@dataclass(frozen=True)
class LinkRecord:
    id: str
    direction: str
    peer_url: str
    peer_name: str
    peer_issuer: str
    peer_subject: str | None
    state: str
    shared_groups: tuple[str, ...]
    connections: tuple[str, ...]
    grants: Grants


class LinkBook:
    """Links by id, established links by the peer's ``(issuer, client subject)``, and
    derived members' linked-org roles by identity. Reloaded when the projection moves."""

    def __init__(self, engine: Engine | None = None, ttl: float = 1.0) -> None:
        self._engine = engine
        self._ttl = ttl
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._position = -1
        self._links: dict[str, LinkRecord] = {}
        self._by_peer: dict[tuple[str, str], str] = {}
        self._roles: dict[str, frozenset[str]] = {}
        # Bumped when the snapshot changes: subscriptions re-check their principal.
        self.epoch = 0

    def _maybe_refresh(self) -> None:
        if self._engine is not None and time.monotonic() - self._checked_at >= self._ttl:
            self.refresh()

    def get(self, link_id: str) -> LinkRecord | None:
        self._maybe_refresh()
        return self._links.get(link_id)

    def all(self) -> list[LinkRecord]:
        self._maybe_refresh()
        return list(self._links.values())

    def by_peer(self, issuer: str, subject: str) -> str | None:
        """The established link whose peer org authenticates as ``(issuer, subject)``."""
        self._maybe_refresh()
        return self._by_peer.get((issuer, subject))

    def is_former_peer(self, issuer: str, subject: str) -> bool:
        """A linked org whose links were all revoked (refused at once). A pending or refused
        request never locks its sender out: only a link that was revoked does."""
        self._maybe_refresh()
        if (issuer, subject) in self._by_peer:
            return False
        return any(
            r.peer_issuer == issuer and r.peer_subject == subject and r.state == "revoked" for r in self._links.values()
        )

    def roles_of(self, issuer: str, subject: str) -> frozenset[str]:
        """A person's linked-org roles (``org:link:<id>#<group>``) on established links."""
        self._maybe_refresh()
        return self._roles.get(f"{issuer}|{subject}", frozenset())

    def refresh(self, *_: Any, blocking: bool = False) -> None:
        if self._engine is None or not self._lock.acquire(blocking=blocking):
            return
        try:
            self._checked_at = time.monotonic()
            with self._engine.connect() as conn:
                pos = conn.execute(
                    select(projection_positions.c.position).where(projection_positions.c.name == LINKS_PROJECTION)
                ).scalar_one_or_none()
                if pos is None or pos <= self._position:
                    return
                rows = conn.execute(select(links_links)).all()
                members = conn.execute(select(links_derived_members)).all()
            records = {
                r.id: LinkRecord(
                    r.id,
                    r.direction,
                    r.peer_url,
                    r.peer_name,
                    r.peer_issuer,
                    r.peer_subject,
                    r.state,
                    tuple(r.shared_groups or ()),
                    tuple(r.connections or ()),
                    Grants.model_validate(r.grants or {}),
                )
                for r in rows
            }
            self._links = records
            self._by_peer = {
                (r.peer_issuer, r.peer_subject): r.id
                for r in records.values()
                if r.state == "established" and r.peer_subject
            }
            roles: dict[str, set[str]] = {}
            for m in members:
                rec = records.get(m.link_id)
                if rec is not None and rec.state == "established":
                    roles.setdefault(m.subject, set()).add(f"org:link:{m.link_id}#{m.remote_group}")
            self._roles = {k: frozenset(v) for k, v in roles.items()}
            self._position = int(pos)
            self.epoch += 1
        except SQLAlchemyError:
            pass
        finally:
            self._lock.release()

    def wait_for(self, predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._checked_at = 0.0
            self.refresh()
            if predicate():
                return True
            time.sleep(0.02)
        return False


# -- the peer protocol ---------------------------------------------------------------------------


class LinkError(Exception):
    """A link operation failed; the message is for the admin."""


def group_members(org: Any, group: str) -> set[str]:
    """The people (``<issuer>|<subject>``) in this org's group ``group``: members
    with the role of that name (roles act as groups) and the users the access
    tuples put in it, through nested groups."""
    from tgzr.orgs.org.access.closure import access_memberships as am

    out: set[str] = set()
    seen: set[str] = set()
    frontier = [f"group:{group}#member"]
    records = [r for r in org.member_book.records() if r.state == "active"]
    with org.read_engine.connect() as conn:
        while frontier:
            userset = frontier.pop()
            if userset in seen:
                continue
            seen.add(userset)
            if userset.startswith("group:"):
                role = userset[len("group:") :].rpartition("#")[0]
                out |= {f"{r.issuer}|{r.subject}" for r in records if role in r.roles}
            for member in conn.execute(select(am.c.member).where(am.c.userset == userset)).scalars():
                if member.startswith("user:"):
                    out.add(member[len("user:") :])
                elif "#" in member:
                    frontier.append(member)
    return out


class LinkService:
    """The org's side of the handshake: runs the ``links`` commands and calls the peer.

    ``token(audience)``: this org's own access token at the shared issuer for the
    peer org's audience (its org identity, identity.md "Org identity (for links)").
    ``http``: the client used to call peers.
    """

    def __init__(
        self, org: Any, *, token: Callable[[str], str] | None = None, http: httpx.Client | None = None
    ) -> None:
        from tgzr.orgs.org.auth import system_principal

        self.org = org
        self.token = token or self._client_credentials_token
        self.http = http or httpx.Client(timeout=15, follow_redirects=False)
        self.system = system_principal("links", ("links:*",))
        self._token_cache: dict[str, tuple[float, str]] = {}
        self._audiences: dict[str, str] = {}
        self._syncers: dict[str, LinkSyncer] = {}
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- identity -----------------------------------------------------------------

    @property
    def own_subject(self) -> str:
        s = self.org.settings
        return s.org_client_subject or s.org_client_id or ""

    @property
    def own_url(self) -> str:
        return (self.org.settings.public_url or "").rstrip("/")

    def _client_credentials_token(self, audience: str) -> str:
        """Client credentials at the issuer's token endpoint (``org_client_id`` and
        ``secrets/org_client_secret``), for the peer's audience."""
        now = time.time()
        hit = self._token_cache.get(audience)
        if hit and hit[0] > now + 30:
            return hit[1]
        s = self.org.settings
        if not s.org_client_id or s.org_client_secret is None:
            raise LinkError(
                "this org has no org identity: set ORG_CLIENT_ID and secrets/org_client_secret "
                "(a confidential client with the client_credentials grant at the org's issuer)"
            )
        disc = self.http.get(s.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration").json()
        r = self.http.post(
            disc["token_endpoint"],
            data={
                "grant_type": "client_credentials",
                "client_id": s.org_client_id,
                "client_secret": s.org_client_secret.get_secret_value(),
                "audience": audience,
            },
        )
        if r.status_code >= 400:
            raise LinkError(f"the issuer refused this org's client credentials ({r.status_code})")
        body = r.json()
        self._token_cache[audience] = (now + float(body.get("expires_in", 300)), str(body["access_token"]))
        return self._token_cache[audience][1]

    def info(self, base: str) -> dict[str, Any]:
        """The peer's ``/info`` (unauthenticated): its name, issuer and audience."""
        try:
            info = self.http.get(base.rstrip("/") + "/info").json()
        except (httpx.HTTPError, ValueError) as e:
            raise LinkError(f"{base} cannot be reached: {e}") from e
        auth = info.get("auth") or {}
        if auth.get("audience"):
            self._audiences[base.rstrip("/")] = str(auth["audience"])
        return info

    def peer_token(self, base: str) -> str:
        base = base.rstrip("/")
        if base not in self._audiences:
            self.info(base)
        return self.token(self._audiences.get(base, ""))

    def _call(self, method: str, base: str, path: str, **kw: Any) -> httpx.Response:
        url = base.rstrip("/") + path
        try:
            r = self.http.request(method, url, headers={"Authorization": f"Bearer {self.peer_token(base)}"}, **kw)
        except httpx.TransportError as e:
            raise LinkError(f"{url} cannot be reached: {e}") from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.text
            except ValueError:
                detail = r.text
            raise LinkError(f"{url} refused ({r.status_code}): {detail}")
        return r

    def _run(self, command: str, payload: Any, aggregate_id: str | None = None, principal: Any = None) -> Any:
        return self.org.commands.execute(principal or self.system, "links.Link", command, payload, aggregate_id)

    def _wait(self, position: int) -> None:
        runner = self.org.projections.get(LINKS_PROJECTION)
        if self.org.followers.running:
            runner.wait_for(position, 5.0)
        else:
            runner.catch_up()
        self.org.link_book.refresh(blocking=True)

    # -- requesting side ------------------------------------------------------------

    def request(self, principal: Any, payload: RequestLink) -> LinkRow:
        """Ask ``payload.target_url`` for a link (the admin's approval of the shared groups)."""
        self.org._access_check(principal, PERM_ADMIN, "org:self")
        info = self.info(payload.target_url)
        issuer = str((info.get("auth") or {}).get("issuer") or "")
        own_issuer = self.org.settings.oidc_issuer
        if issuer != own_issuer:
            raise LinkError(
                f"{payload.target_url} uses the identity provider {issuer or '(none)'}, this org uses {own_issuer}: "
                "linking orgs with different issuers is refused"
            )
        link_id = str(uuid.uuid4())
        record = RecordOutgoing(
            **payload.model_dump(),
            link_id=link_id,
            peer_issuer=issuer,
            peer_name=str(info.get("organization") or ""),
        )
        res = self._run("record_outgoing", record)
        self._wait(res.position)
        body = IncomingRequest(
            link_id=link_id,
            requester_url=self.own_url,
            requester_name=self.org.settings.name,
            message=payload.message,
            shared_groups=payload.shared_groups,
            connections=payload.connections,
        )
        r = self._call("POST", payload.target_url, "/links/requests", json=body.model_dump())
        status = LinkStatus.model_validate(r.json())
        try:
            self._follow(link_id, status)
        except LinkError:
            # This org refuses the target's answer: end the link on both sides, so the target
            # does not keep a link this org never established.
            self.revoke(self.system, link_id, "the requesting org refused the target's answer")
            raise
        return self.get(link_id)

    def _follow(self, link_id: str, status: LinkStatus) -> None:
        """Record what the target says about an outgoing link (its answer to the request,
        or ``GET /links/{id}``)."""
        link = self.org.link_book.get(link_id)
        if link is None:
            return
        if status.state == "established" and link.state == "pending":
            self._established(link_id, status, self._proven_subject(status))
        elif status.state == "refused" and link.state == "pending":
            res = self._run("refuse", RefuseLink(reason="refused by the target org"), link_id)
            self._wait(res.position)
        elif status.state in ("refused", "revoked") and link.state == "established":
            self.peer_revoked(link_id, "revoked by the target org")

    def _proven_subject(self, status: LinkStatus) -> str:
        """The target's client subject, proven by its token for this org's audience (never
        taken from its word alone: a target could otherwise name anyone, a member included)."""
        from tgzr.orgs.org.auth import AuthError

        if not status.proof:
            raise LinkError("the target org sent no proof of its identity: it must run a tgzr.orgs.org with links")
        try:
            claims = self.org.authenticator.verify(status.proof)
        except AuthError as e:
            raise LinkError(f"the target org's proof of identity was refused: {e}") from None
        if str(claims["sub"]) != status.org_subject:
            raise LinkError("the target org's proof of identity names another client than its answer")
        return status.org_subject

    def check_peer_identity(self, issuer: str, subject: str, link_id: str) -> None:
        """A peer org's client must not be someone this org already knows otherwise (a
        member or a service: the link would take over their identity), nor the peer of
        another established link (one link per pair of orgs)."""
        if not subject:
            raise LinkError("the peer org has no client subject")
        if self.org.member_book.by_identity(issuer, subject) is not None:
            raise LinkError(f"{subject} is a member of this org, not another org's identity: link refused")
        if self.org.service_book.by_identity(issuer, subject) is not None:
            raise LinkError(f"{subject} is a service of this org, not another org's identity: link refused")
        other = self.org.link_book.by_peer(issuer, subject)
        if other is not None and other != link_id:
            raise LinkError(f"this org is already linked with that org (link {other}): revoke that link first")

    def _established(self, link_id: str, status: LinkStatus, peer_subject: str) -> None:
        link = self.org.link_book.get(link_id)
        assert link is not None
        self.check_peer_identity(link.peer_issuer, peer_subject, link_id)
        res = self._run(
            "record_established",
            RecordEstablished(peer_subject=peer_subject, peer_name=status.org_name, grants=status.grants),
            link_id,
        )
        self._wait(res.position)

    def peer_accepted(self, link_id: str, claims: dict[str, Any]) -> None:
        """``POST /links/{id}/accepted``: the target says it accepted. Confirmed by
        asking the target (over the URL this org sent the request to)."""
        link = self.org.link_book.get(link_id)
        if link is None or link.direction != "outgoing":
            raise LinkError("unknown link")
        if link.state == "established":
            return
        status = LinkStatus.model_validate(self._call("GET", link.peer_url, f"/links/{link_id}").json())
        if status.state != "established":
            raise LinkError(f"the target says the link is {status.state}")
        if status.org_subject != str(claims.get("sub")):
            raise LinkError("the caller is not the org this link was requested from")
        self._established(link_id, status, status.org_subject)  # proven by the caller's own token

    def refresh(self, link_id: str) -> LinkRow:
        """Ask the peer where the link stands (after a lost notification): an outgoing request
        it accepted or refused, or a link it revoked."""
        link = self.org.link_book.get(link_id)
        if link is None:
            raise LinkError("unknown link")
        if link.state not in ("pending", "established") or (
            link.direction == "incoming" and link.state != "established"
        ):
            return self.get(link_id)
        status = LinkStatus.model_validate(self._call("GET", link.peer_url, f"/links/{link_id}").json())
        if link.direction == "outgoing":
            self._follow(link_id, status)
        elif status.state in ("refused", "revoked"):
            self.peer_revoked(link_id, "revoked by the requesting org")
        return self.get(link_id)

    # -- target side -----------------------------------------------------------------

    def incoming(self, claims: dict[str, Any], body: IncomingRequest) -> LinkStatus:
        """``POST /links/requests`` from another org. Its token is verified (same issuer), and
        the org at ``requester_url`` must publish that token's subject as its link identity:
        a person's token, or another org claiming this URL, is refused."""
        issuer, subject = str(claims["iss"]), str(claims["sub"])
        info = self.info(body.requester_url)
        published = str(((info.get("links") or {}).get("org_subject")) or "")
        if str((info.get("auth") or {}).get("issuer") or "") != issuer or published != subject:
            raise LinkError(
                f"{body.requester_url} does not publish {subject} as its org identity: a link request must come "
                "from the org at that URL, with its own client"
            )
        self.check_peer_identity(issuer, subject, body.link_id)
        record = RecordIncoming(**body.model_dump(), peer_issuer=issuer, peer_subject=subject)
        res = self._run("record_incoming", record)
        self._wait(max(res.position, self.org.store.max_position()))  # the policy is read below
        policy = self._policy()
        if policy is not None and self._auto(policy, body, record.peer_subject):
            link = self.org.link_book.get(body.link_id)
            assert link is not None
            grants = policy.default_grants
            grants = Grants(
                relations=grants.relations,
                derived_membership=[d for d in grants.derived_membership if d.remote_group in link.shared_groups],
                connections=[c for c in grants.connections if c.for_app in link.connections],
            )
            res = self.org.commands.execute(
                self.system, "links.Link", "accept", AcceptLink(**grants.model_dump()), body.link_id
            )
            self._wait(res.position)
            self.start_sync(body.link_id)
        return self.status(body.link_id)

    def _policy(self) -> SetLinkPolicy | None:
        with self.org.read_engine.connect() as conn:
            r = conn.execute(select(links_policy)).first()
        if r is None:
            return None
        return SetLinkPolicy(auto_accept=list(r.auto_accept), default_grants=Grants.model_validate(r.default_grants))

    @staticmethod
    def _auto(policy: SetLinkPolicy, body: IncomingRequest, subject: str) -> bool:
        wanted = {a.rstrip("/") for a in policy.auto_accept}
        return "*" in wanted or body.requester_url.rstrip("/") in wanted or subject in wanted

    def accept(self, principal: Any, link_id: str, grants: AcceptLink) -> LinkRow:
        res = self.org.commands.execute(principal, "links.Link", "accept", grants, link_id)
        self._wait(res.position)
        link = self.org.link_book.get(link_id)
        assert link is not None
        try:
            self._call("POST", link.peer_url, f"/links/{link_id}/accepted", json={})
        except LinkError as e:  # the requester asks again later (refresh)
            log.warning("link %s: could not tell %s it was accepted: %s", link_id, link.peer_url, e)
        self.start_sync(link_id)
        return self.get(link_id)

    def refuse(self, principal: Any, link_id: str, reason: str = "") -> LinkRow:
        res = self.org.commands.execute(principal, "links.Link", "refuse", {"reason": reason}, link_id)
        self._wait(res.position)
        link = self.org.link_book.get(link_id)
        if link is not None:
            self._notify(link, f"/links/{link_id}/revoked", {"reason": reason})
        return self.get(link_id)

    def status(self, link_id: str) -> LinkStatus:
        link = self.org.link_book.get(link_id)
        if link is None:
            raise LinkError("unknown link")
        try:
            proof: str | None = self.peer_token(link.peer_url)
        except LinkError as e:  # no org identity: the asking org refuses to trust the answer
            log.warning("link %s: no proof of identity for %s: %s", link_id, link.peer_url, e)
            proof = None
        return LinkStatus(
            id=link_id,
            state=link.state,
            grants=link.grants,
            org_subject=self.own_subject,
            org_name=self.org.settings.name,
            proof=proof,
        )

    # -- both sides ---------------------------------------------------------------------

    def revoke(self, principal: Any, link_id: str, reason: str = "") -> LinkRow:
        """Unlink here at once, then tell the peer (which unlinks on its side)."""
        link = self.org.link_book.get(link_id)
        if link is None:
            raise LinkError("unknown link")
        res = self.org.commands.execute(principal, "links.Link", "revoke", {"reason": reason}, link_id)
        self._wait(res.position)
        self.stop_sync(link_id)
        self._notify(link, f"/links/{link_id}/revoked", {"reason": reason})
        return self.get(link_id)

    def _notify(self, link: LinkRecord, path: str, body: dict[str, Any]) -> None:
        """Tell the peer; while the org runs, a failed notice is retried in the background
        (with backoff, for a day) so the peer's side ends too."""
        try:
            self._call("POST", link.peer_url, path, json=body)
            return
        except LinkError as e:
            log.warning("link %s: could not tell %s (%s): %s; retrying", link.id, link.peer_url, path, e)
        if not self.org.followers.running:
            return

        def retry() -> None:
            delay, deadline = 5.0, time.monotonic() + 86400
            while not self._stop.wait(delay) and time.monotonic() < deadline:
                try:
                    self._call("POST", link.peer_url, path, json=body)
                    log.info("link %s: told %s (%s)", link.id, link.peer_url, path)
                    return
                except LinkError as e:
                    log.info("link %s: still cannot tell %s: %s", link.id, link.peer_url, e)
                delay = min(delay * 2, 600.0)

        threading.Thread(target=retry, name=f"link-notice-{link.id[:8]}", daemon=True).start()

    def peer_revoked(self, link_id: str, reason: str = "") -> None:
        res = self._run("record_peer_revoked", RecordPeerRevoked(reason=reason), link_id)
        self._wait(res.position)
        self.stop_sync(link_id)

    def get(self, link_id: str) -> LinkRow:
        with self.org.read_engine.connect() as conn:
            r = conn.execute(select(links_links).where(links_links.c.id == link_id)).first()
        if r is None:
            raise LinkError("unknown link")
        return _row(r)

    def peer_link(self, principal: Any, link_id: str) -> LinkRecord:
        """The link ``principal`` (a linked org) may act on: its own, established."""
        link = self.org.link_book.get(link_id)
        if principal.kind != "link" or link is None or principal.link_id != link_id:
            from tgzr.orgs.org.auth import Forbidden

            raise Forbidden("links:peer", f"org:link:{link_id}")
        return link

    # -- shared members (requesting side) --------------------------------------------------

    def shared_members(self, link: LinkRecord) -> SharedMembers:
        """The members of the groups this org agreed to share on ``link`` (only those)."""
        if link.direction != "outgoing" or link.state != "established":
            return SharedMembers(groups={})
        asked = _remote_groups(link.grants.model_dump()) & set(link.shared_groups)
        return SharedMembers(groups={g: sorted(group_members(self.org, g)) for g in sorted(asked)})

    def members_stream(self, link: LinkRecord, still_allowed: Callable[[], bool]) -> Iterator[str]:
        """SSE frames: the shared members at once, then again whenever they change."""
        last: dict[str, list[str]] | None = None
        position = self.org.store.max_position()
        last_frame = time.monotonic()
        while still_allowed():
            current = self.shared_members(self.org.link_book.get(link.id) or link).groups
            if current != last:
                last = current
                yield f"event: links.members\ndata: {json.dumps({'groups': current}, separators=(',', ':'))}\n\n"
                last_frame = time.monotonic()
            elif time.monotonic() - last_frame >= 15:
                yield ": keep-alive\n\n"
                last_frame = time.monotonic()
            self.org.store.wait_for_new(position, 1.0)
            position = self.org.store.max_position()

    # -- derived membership sync (target side) ---------------------------------------------

    def sync_once(self, link_id: str) -> bool:
        """Full resync: read the requesting org's shared members and record changes."""
        link = self.org.link_book.get(link_id)
        if link is None or link.direction != "incoming" or link.state != "established":
            return False
        body = SharedMembers.model_validate(self._call("GET", link.peer_url, f"/links/{link_id}/members").json())
        return self.record_members(link_id, body.groups)

    def record_members(self, link_id: str, groups: dict[str, list[str]]) -> bool:
        link = self.org.link_book.get(link_id)
        if link is None or link.state != "established":
            return False
        changed = False
        for group in sorted(_remote_groups(link.grants.model_dump())):
            res = self.org.commands.execute(
                self.system,
                "links.Link",
                "sync_members",
                SyncMembers(remote_group=group, subjects=groups.get(group, [])),
                link_id,
            )
            if res.events:
                changed = True
                self._wait(res.position)
        return changed

    def start_sync(self, link_id: str) -> None:
        """Follow the requesting org's shared members (SSE), when the org runs."""
        link = self.org.link_book.get(link_id)
        if (
            not self.org.followers.running
            or link is None
            or link.direction != "incoming"
            or not link.grants.derived_membership
        ):
            return
        with self._guard:
            if link_id in self._syncers:
                return
            syncer = self._syncers[link_id] = LinkSyncer(self, link_id)
        syncer.start()

    def stop_sync(self, link_id: str) -> None:
        with self._guard:
            syncer = self._syncers.pop(link_id, None)
        if syncer is not None:
            syncer.stop()

    def start(self) -> None:
        for link in self.org.link_book.all():
            if link.state == "established":
                self.start_sync(link.id)

    def stop(self) -> None:
        self._stop.set()  # ends the notice retries too
        with self._guard:
            syncers, self._syncers = list(self._syncers.values()), {}
        for s in syncers:
            s.stop()


class LinkSyncer:
    """One thread per established incoming link with derived membership: follows
    ``GET /links/{id}/members/stream`` on the requesting org; reconnects with a full
    resync (and at least every ``resync_every`` seconds: the daily resync)."""

    def __init__(self, service: LinkService, link_id: str, resync_every: float = 86400) -> None:
        self.service = service
        self.link_id = link_id
        self.resync_every = resync_every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"link-sync-{link_id[:8]}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            link = self.service.org.link_book.get(self.link_id)
            if link is None or link.state != "established":
                return
            started = time.monotonic()
            try:
                url = f"{link.peer_url}/links/{self.link_id}/members/stream"
                token = self.service.peer_token(link.peer_url)
                headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
                with self.service.http.stream("GET", url, headers=headers, timeout=None) as r:
                    if r.status_code in (403, 404):
                        # The requesting org no longer shares: ask where the link stands (a
                        # revocation whose notice was lost ends the link here too).
                        self.service.refresh(self.link_id)
                    if r.status_code >= 400:
                        raise LinkError(f"{url} refused ({r.status_code})")
                    backoff = 1.0
                    data = ""
                    for line in r.iter_lines():
                        if self._stop.is_set() or time.monotonic() - started > self.resync_every:
                            break
                        if line.startswith("data:"):
                            data += line[5:].strip()
                        elif line == "" and data:
                            groups = json.loads(data).get("groups") or {}
                            self.service.record_members(self.link_id, groups)
                            data = ""
            except Exception as e:  # noqa: BLE001 - reconnect on anything
                log.info("link %s: member sync interrupted: %s", self.link_id, e)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 60.0)
