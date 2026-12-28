"""Built-in ``links`` module: links between orgs (cross-org.md, V3-D25, V3-D38, V3-D90).

A link lets an org act **as an org** in another org (the link principal
``org:link:<id>``). People are never linked: a person from another org is invited
like any member, or joins an org with open membership (V3-D38).

- ``links.Link`` (stream id = the link id, the same on both sides): Requested
  (outgoing or incoming), CodeGiven (requesting side, for a request with a code),
  Accepted (target side, with the grants and the tuples they write), Established
  (requesting side), Refused, Revoked.
- ``links.Policy`` (one stream): the auto-accept policy.
- Projection ``links.links``: ``links_links`` (one row per link) and ``links_policy``.
- The link's tuples (relations to ``org:link:<id>``) are applied by the access
  closure index from ``Link.Accepted`` / ``Link.Revoked`` (the same events).

**A linked org is its address.** It signs its calls with its own key. The key is read at its
address, or, for a link made with a code (the peer cannot be reached), kept with the link
once the two admins confirmed it.

Peer calls (HTTP, :class:`LinkService`) are made by the org's ``/links``
routes, never inside a command. :class:`LinkBook` is what authentication reads:
the links by the peer's address.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import JSON, Boolean, Column, Engine, Integer, MetaData, String, Table, delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from tgzr.orgs.contract import NoParams
from tgzr.orgs.contract.builtins import links as contract
from tgzr.orgs.contract.builtins.links import (
    POLICY_STREAM_ID,
    AcceptLink,
    Grants,
    IncomingRequest,
    LinkRow,
    LinkStatus,
    RecordCode,
    RecordEstablished,
    RecordIncoming,
    RecordOutgoing,
    RecordPeerRevoked,
    RefuseLink,
    RequestLink,
    RevokeLink,
    SetLinkPolicy,
    link_tuples,
)
from tgzr.orgs.eventstore import AggregateNotFound
from tgzr.orgs.eventstore.schema import followers
from tgzr.orgs.org.access import AccessModelError, make_tuple
from tgzr.orgs.org.modules import CommandCtx, CommandRejected, Module, OrgAggregate, Projection, QueryCtx, event
from tgzr.orgs.org.service_tokens import ORG_ISSUER, ServiceTokenError, claimed_org, public_jwk, verify_org_token

if TYPE_CHECKING:
    from tgzr.orgs.org.auth import Principal

log = logging.getLogger(__name__)

NAMESPACE = "links"
PERM_ADMIN = "links:admin"  # request, accept, refuse, revoke, set the policy
PERM_READ = "links:read"
PERM_SYSTEM = "links:system"  # the org itself (records what peers tell it)
LINKS_PROJECTION = "links.links"

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: a code is read aloud
CODE_LENGTH = 8
MAX_PENDING = 50  # incoming requests waiting, by address and with a code: anyone may send one
FOLLOW_PENDING = 30.0  # how often an org linked with a code asks its peer, which cannot call it
FOLLOW_ESTABLISHED = 600.0

module = Module(
    namespace=NAMESPACE,
    version="1.1.0",  # 1.1.0 (V3-D90): links by address or with a code
    publisher="tgzr.orgs.org",
    description="Links between orgs: handshake, the link principal, revocation (built in)",
    permissions={
        PERM_ADMIN: {"org": "admin"},
        PERM_READ: {"org": "admin"},
    },
    migrations=Path(__file__).parent / "links_migrations",
    rebuild_on_upgrade=[LINKS_PROJECTION],
)


def new_code() -> str:
    """A code to read over the phone: ``K7MR-42PX``."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{code[:4]}-{code[4:]}"


def hash_code(link_id: str, code: str) -> str:
    """What the target keeps of a code: its admin must get it from the other admin."""
    text = "".join(c for c in code.upper() if c.isalnum())
    return hashlib.sha256(f"{link_id}:{text}".encode()).hexdigest()


# -- aggregates --------------------------------------------------------------------------------


class Link(OrgAggregate):
    TOPIC = "links.Link"
    direction: str = ""
    state: str = ""  # pending, established, refused, revoked
    peer_url: str = ""
    by_code: bool = False
    code_hash: str = ""
    connections: list[str] = []  # noqa: RUF012 - replaced, never mutated
    grants: dict[str, Any] = {}  # noqa: RUF012
    tuples: list[str] = []  # noqa: RUF012

    Requested = contract.LinkRequested
    CodeGiven = contract.LinkCodeGiven
    Accepted = contract.LinkAccepted
    Established = contract.LinkEstablished
    Refused = contract.LinkRefused
    Revoked = contract.LinkRevoked

    @event(Requested)
    def _requested(
        self,
        direction: str,
        peer_url: str,
        peer_issuer: str,
        peer_name: str = "",
        peer_subject: str | None = None,
        message: str = "",
        connections: list[str] | None = None,
        requested_by: str = "",
        by_code: bool = False,
        peer_key: str = "",
        code_hash: str = "",
    ) -> None:
        self.direction = direction
        self.state = "pending"
        self.peer_url = peer_url
        self.by_code = by_code
        self.code_hash = code_hash
        self.connections = list(connections or [])
        self.grants, self.tuples = {}, []

    @event(CodeGiven)
    def _code_given(self, code: str) -> None:
        pass

    @event(Accepted)
    def _accepted(self, grants: Any, tuples: list[str], auto: bool = False) -> None:
        self.state = "established"
        self.grants = _dump(grants)
        self.tuples = list(tuples)

    @event(Established)
    def _established(self, peer_subject: str, grants: Any, peer_name: str = "") -> None:
        self.state = "established"
        self.grants = _dump(grants)

    @event(Refused)
    def _refused(self, reason: str = "") -> None:
        self.state = "refused"

    @event(Revoked)
    def _revoked(self, by: str, reason: str = "", tuples: list[str] | None = None) -> None:
        self.state = "revoked"
        self.tuples = []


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


# -- commands ------------------------------------------------------------------------------------


@module.command(contract.record_outgoing, aggregate=Link, permission=PERM_SYSTEM)
def record_outgoing(ctx: CommandCtx, payload: RecordOutgoing) -> Link:
    """Record this org's request before it is sent."""
    link = _load(ctx, Link, payload.link_id)
    if link.state:
        raise CommandRejected(f"link {payload.link_id} already exists")
    link._requested(
        direction="outgoing",
        peer_url=payload.target_url,
        peer_issuer=payload.peer_issuer,
        peer_name=payload.peer_name,
        message=payload.message,
        connections=payload.connections,
        requested_by=ctx.principal.actor,
        by_code=payload.by_code,
    )
    return link


@module.command(contract.record_incoming, aggregate=Link, permission=PERM_SYSTEM)
def record_incoming(ctx: CommandCtx, payload: RecordIncoming) -> Link:
    """Record a request another org sent (pending until accepted or refused)."""
    link = _load(ctx, Link, payload.link_id)
    if link.state:
        raise CommandRejected(f"link {payload.link_id} already exists")
    link._requested(
        direction="incoming",
        peer_url=payload.requester_url,
        peer_issuer=payload.issuer,
        peer_name=payload.requester_name,
        peer_subject=payload.requester_url,
        message=payload.message,
        connections=payload.connections,
        by_code=bool(payload.key),
        peer_key=payload.key,
        code_hash=payload.code_hash,
    )
    return link


@module.command(contract.record_code, aggregate=Link, permission=PERM_SYSTEM)
def record_code(ctx: CommandCtx, link: Link, payload: RecordCode) -> None:
    """The code the target org gave for this org's request."""
    if link.direction != "outgoing" or link.state != "pending" or not link.by_code:
        raise CommandRejected("only a pending request with a code has one")
    link._code_given(code=payload.code)


def check_only_link(org: Any, link_id: str, peer_url: str) -> None:
    """Two orgs have at most one link."""
    other = org.link_book.established_with(peer_url)
    if other is not None and other.id != link_id:
        raise CommandRejected(f"this org is already linked with {peer_url} (link {other.id}): revoke that link first")


def check_grants(ctx: CommandCtx, link: Link, grants: Grants) -> list[str]:
    """Refuse grants the request does not allow; the link's tuples."""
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
    if link.by_code and not payload.code.strip():
        raise CommandRejected(f"this request needs the code that an admin of {link.peer_url} can tell you")
    if link.by_code and not hmac.compare_digest(hash_code(link.id, payload.code), link.code_hash):
        raise CommandRejected(
            f"this is not the code of this request: ask an admin of {link.peer_url} for it, by phone or in a chat "
            "you trust. If they did not ask for this link, refuse it"
        )
    check_only_link(ctx.module.org, link.id, link.peer_url)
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
    """Unlink: the link's tuples and connections go in this event's transaction."""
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
    check_only_link(ctx.module.org, link.id, link.peer_url)
    link._established(peer_subject=link.peer_url, peer_name=payload.peer_name, grants=payload.grants)


@module.command(contract.record_peer_revoked, aggregate=Link, permission=PERM_SYSTEM)
def record_peer_revoked(ctx: CommandCtx, link: Link, payload: RecordPeerRevoked) -> None:
    if link.state in ("revoked", "refused"):
        return
    link._revoked(by="peer", reason=payload.reason, tuples=list(link.tuples))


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
    Column("by_code", Boolean, nullable=False),
    Column("peer_key", String(100), nullable=False),  # by_code, incoming: the key the admins confirmed
    Column("code", String(40), nullable=False),  # by_code, outgoing: what to tell the target's admin
    Column("message", String(2000), nullable=False),
    Column("connections", JSON, nullable=False),
    Column("grants", JSON, nullable=False),
    Column("reason", String(2000), nullable=False),
    Column("version", Integer, nullable=False),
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
            Link.CodeGiven.TOPIC,
            Link.Accepted.TOPIC,
            Link.Established.TOPIC,
            Link.Refused.TOPIC,
            Link.Revoked.TOPIC,
            Policy.Set.TOPIC,
        }
    )

    def handle(self, conn, ev) -> None:
        t = links_links
        lid, d, v = ev.stream_id, ev.data, ev.stream_version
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
                        by_code=bool(d.get("by_code")),
                        peer_key=d.get("peer_key") or "",
                        code="",
                        message=d.get("message") or "",
                        connections=list(d.get("connections") or []),
                        grants=Grants().model_dump(mode="json"),
                        reason="",
                        version=v,
                    )
                )
            case "links.Link.CodeGiven":
                conn.execute(update(t).where(row).values(code=d["code"], version=v))
            case "links.Link.Accepted":
                conn.execute(update(t).where(row).values(state="established", grants=_dump(d["grants"]), version=v))
            case "links.Link.Established":
                values: dict[str, Any] = {
                    "state": "established",
                    "grants": _dump(d["grants"]),
                    "code": "",
                    "version": v,
                }
                if d.get("peer_name"):
                    values["peer_name"] = d["peer_name"]
                conn.execute(update(t).where(row).values(**values))
            case "links.Link.Refused":
                conn.execute(
                    update(t).where(row).values(state="refused", code="", reason=d.get("reason") or "", version=v)
                )
            case "links.Link.Revoked":
                conn.execute(
                    update(t).where(row).values(state="revoked", code="", reason=d.get("reason") or "", version=v)
                )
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
        message=r.message,
        connections=list(r.connections or []),
        grants=Grants.model_validate(r.grants or {}),
        reason=r.reason,
        by_code=r.by_code,
        code=r.code,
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


# -- what authentication reads ------------------------------------------------------------------


@dataclass(frozen=True)
class LinkRecord:
    id: str
    direction: str
    peer_url: str
    peer_name: str
    state: str
    connections: tuple[str, ...]
    grants: Grants
    by_code: bool
    peer_key: str  # a link made with a code, on the target's side; else the key is at the peer's address


class LinkBook:
    """Links by id and by the peer's address. Reloaded when the projection moves."""

    def __init__(self, engine: Engine | None = None, ttl: float = 1.0) -> None:
        self._engine = engine
        self._ttl = ttl
        self._lock = threading.Lock()
        self._checked_at = 0.0
        self._position = -1
        self._links: dict[str, LinkRecord] = {}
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

    def established_with(self, url: str) -> LinkRecord | None:
        """The link with the org at the address ``url`` (at most one is established)."""
        return next((r for r in self.all() if r.state == "established" and r.peer_url == url), None)

    def revoked_with(self, url: str) -> list[LinkRecord]:
        """The former links with the org at the address ``url``."""
        return [r for r in self.all() if r.state == "revoked" and r.peer_url == url]

    def refresh(self, *_: Any, blocking: bool = False) -> None:
        if self._engine is None or not self._lock.acquire(blocking=blocking):
            return
        try:
            self._checked_at = time.monotonic()
            with self._engine.connect() as conn:
                pos = conn.execute(
                    select(followers.c.position).where(followers.c.name == LINKS_PROJECTION)
                ).scalar_one_or_none()
                if pos is None or pos <= self._position:
                    return
                rows = conn.execute(select(links_links)).all()
            records = {
                r.id: LinkRecord(
                    r.id,
                    r.direction,
                    r.peer_url,
                    r.peer_name,
                    r.state,
                    tuple(r.connections or ()),
                    Grants.model_validate(r.grants or {}),
                    r.by_code,
                    r.peer_key,
                )
                for r in rows
            }
            self._links = records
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


class PeerRefused(LinkError):
    """The peer org answered, and said no: asking again changes nothing."""


NOT_RECOGNIZED = (
    "this org does not recognize the org that signed this token: they are not linked, or its address or key changed"
)


def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def address_problem(url: str, asked: str | None = None) -> str | None:
    """Why the org that answers at ``url`` cannot be taken for the one it says it is: without
    https, anyone on the network could answer. On one computer there is no network.

    ``asked``: the address of this org, when the org at ``url`` is asking it for a link. Its
    ``127.0.0.1`` is this computer only if it reached this org at such an address too."""
    if url.startswith("https://"):
        return None
    if _is_loopback(urlsplit(url).hostname) and (asked is None or _is_loopback(urlsplit(asked).hostname)):
        return None
    return f"{url} is not an https address: anyone on the network could answer in the place of that org"


class LinkService:
    """The org's side of the handshake: runs the ``links`` commands and calls the peer, with this
    org's own tokens (V3-D90). ``http``: the client used to call peers.
    """

    def __init__(self, org: Any, *, http: httpx.Client | None = None) -> None:
        from tgzr.orgs.org.auth import system_principal

        self.org = org
        self.http = http or httpx.Client(timeout=15, follow_redirects=False)
        self.system = system_principal("links", ("links:*",))
        self._stop = threading.Event()

    # -- identity -----------------------------------------------------------------

    @property
    def own_url(self) -> str:
        return (self.org.settings.public_url or "").rstrip("/")

    def _own_address(self) -> str:
        if not self.own_url:
            raise LinkError("this org has no public address, by which other orgs know it: set PUBLIC_URL")
        return self.own_url

    def peer_token(self, url: str) -> str:
        """This org's token for the org at the address ``url``, and no other."""
        return self.org.service_tokens.org_token(self._own_address(), url.rstrip("/"))

    def verify_peer(self, token: str, link: LinkRecord) -> dict[str, Any]:
        """The claims of ``token``, signed by the peer of ``link``."""
        from tgzr.orgs.org.auth import AuthError
        from tgzr.orgs.org.peers import OrgUnreachable

        def verify(keys: dict[str, Any]) -> dict[str, Any]:
            return verify_org_token(token, keys, issuer=link.peer_url, audience=self.own_url)

        try:
            if link.peer_key:
                return verify({"keys": [public_jwk(link.peer_key)]})
            return self.org.peers.check(link.peer_url, verify)
        except (ServiceTokenError, OrgUnreachable) as e:
            # The caller is nobody yet: it is told nothing about this org's links.
            log.warning("link %s: a call from %s was refused: %s", link.id, link.peer_url, e)
            raise AuthError(NOT_RECOGNIZED) from e

    def peer_of(self, link_id: str, token: str) -> LinkRecord:
        """The link ``link_id``, whatever its state, when its peer signed ``token``."""
        from tgzr.orgs.org.auth import AuthError

        link = self.org.link_book.get(link_id)
        if link is None:
            raise AuthError(NOT_RECOGNIZED)
        self.verify_peer(token, link)
        return link

    def principal(self, token: str) -> Principal:
        """A linked org acting as an org here: only the relations its link was granted."""
        from tgzr.orgs.org.auth import AuthError, NotAMember, Principal

        try:
            url = claimed_org(token)
        except ServiceTokenError as e:
            raise AuthError(str(e)) from e
        link = self.org.link_book.established_with(url)
        if link is not None:
            claims = self.verify_peer(token, link)
            return Principal(
                issuer=ORG_ISSUER, subject=url, app=ORG_ISSUER, claims=claims, kind="link", link_id=link.id
            )
        for former in self.org.link_book.revoked_with(url):
            try:
                self.verify_peer(token, former)
            except AuthError:
                continue  # that link had another key
            raise NotAMember("the link with this org was revoked")
        raise AuthError(NOT_RECOGNIZED)

    # -- calls --------------------------------------------------------------------

    def info(self, base: str) -> dict[str, Any]:
        """The peer's ``/info`` (unauthenticated): its name, address and issuer."""
        try:
            info = self.http.get(base.rstrip("/") + "/info").json()
        except (httpx.HTTPError, ValueError) as e:
            raise LinkError(f"{base} cannot be reached: {e}") from e
        if not isinstance(info, dict) or not isinstance(info.get("auth"), dict):
            raise LinkError(f"{base} is not a tgzr org")
        return info

    def _call(self, method: str, base: str, path: str, **kw: Any) -> httpx.Response:
        url = base.rstrip("/") + path
        try:
            r = self.http.request(method, url, headers={"Authorization": f"Bearer {self.peer_token(base)}"}, **kw)
        except httpx.TransportError as e:
            raise LinkError(f"{url} cannot be reached: {e}") from e
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.text
            except (ValueError, AttributeError):
                detail = r.text
            refused = PeerRefused if r.status_code < 500 and r.status_code != 429 else LinkError
            raise refused(f"{url} refused ({r.status_code}): {detail}")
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

    def _target(self, url: str) -> dict[str, Any]:
        """The ``/info`` of the org to ask, once it is known to be the one at that address."""
        own = self._own_address()
        if url == own:
            raise LinkError("an org cannot be linked with itself")
        if problem := address_problem(url):
            raise LinkError(problem)
        info = self.info(url)
        links = info.get("links") or {}
        if "url" not in links:
            raise LinkError(f"{url} runs a tgzr.orgs.org that links orgs in the former way: update it first")
        # What this org signs is for one address: another org could pass it on otherwise.
        if links["url"] != url:
            said = f"its address is {links['url']}: ask that address" if links["url"] else "it has none (PUBLIC_URL)"
            raise LinkError(f"the org at {url} says {said}")
        return info

    def request(self, principal: Any, payload: RequestLink) -> LinkRow:
        """Ask ``payload.target_url`` for a link."""
        self.org._access_check(principal, PERM_ADMIN, "org:self")
        if self.org.link_book.established_with(payload.target_url) is not None:
            raise LinkError(f"this org is already linked with {payload.target_url}: revoke that link first")
        info = self._target(payload.target_url)
        issuer, own_issuer = str(info["auth"].get("issuer") or ""), self.org.settings.oidc_issuer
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
            issuer=own_issuer,
            key=self.org.service_tokens.public_key if payload.by_code else "",
            message=payload.message,
            connections=payload.connections,
        )
        try:
            r = self._call("POST", payload.target_url, "/links/requests", json=body.model_dump())
        except PeerRefused as e:  # the target recorded nothing: neither side waits for the other
            res = self._run("refuse", RefuseLink(reason=str(e)[:2000]), link_id)
            self._wait(res.position)
            raise
        status = LinkStatus.model_validate(r.json())
        if payload.by_code:
            res = self._run("record_code", RecordCode(code=status.code), link_id)
            self._wait(res.position)
        try:
            self._follow(link_id, status)
        except CommandRejected as e:
            # This org refuses the target's answer: end the link on both sides, so the target
            # does not keep a link this org never established.
            self.revoke(self.system, link_id, "the requesting org refused the target's answer")
            raise LinkError(str(e)) from e
        return self.get(link_id)

    def _follow(self, link_id: str, status: LinkStatus) -> None:
        """Record what the target says about an outgoing link: its answer to the request, or to
        ``GET /links/{id}``. This org called it at its address: that is its proof."""
        link = self.org.link_book.get(link_id)
        if link is None:
            return
        if status.state == "established" and link.state == "pending":
            res = self._run(
                "record_established", RecordEstablished(peer_name=status.org_name, grants=status.grants), link_id
            )
            self._wait(res.position)
        elif status.state in ("refused", "revoked") and link.state == "pending":
            self.refused_by_target(link_id, f"{status.state} by the target org")
        elif status.state in ("refused", "revoked") and link.state == "established":
            self.peer_revoked(link_id, "revoked by the target org")

    def refresh(self, link_id: str) -> LinkRow:
        """Ask the peer where the link stands: an outgoing request it accepted or refused, or a
        link it revoked."""
        link = self.org.link_book.get(link_id)
        if link is None:
            raise LinkError("unknown link")
        if link.state not in ("pending", "established") or (
            link.direction == "incoming" and link.state != "established"
        ):
            return self.get(link_id)
        if link.peer_key:
            raise LinkError(f"{link.peer_url} cannot be called from here: it asks this org by itself")
        status = LinkStatus.model_validate(self._call("GET", link.peer_url, f"/links/{link_id}").json())
        if link.direction == "outgoing":
            self._follow(link_id, status)
        elif status.state in ("refused", "revoked"):
            self.peer_revoked(link_id, "revoked by the requesting org")
        return self.get(link_id)

    # -- target side -----------------------------------------------------------------

    def incoming(self, token: str, body: IncomingRequest) -> LinkStatus:
        """``POST /links/requests`` from another org, which must have signed ``token``: with the key
        at its address, or with the key it sends, to be confirmed with a code."""
        from tgzr.orgs.org.peers import OrgUnreachable

        own, url = self._own_address(), body.requester_url
        if body.issuer != self.org.settings.oidc_issuer:
            raise LinkError(
                f"{url} uses the identity provider {body.issuer or '(none)'}, this org uses "
                f"{self.org.settings.oidc_issuer}: linking orgs with different issuers is refused"
            )
        if url == own:
            raise LinkError("an org cannot be linked with itself")
        self._room_for_one_more(by_code=bool(body.key))

        def verify(keys: dict[str, Any]) -> dict[str, Any]:
            return verify_org_token(token, keys, issuer=url, audience=own)

        try:
            if body.key:
                verify({"keys": [public_jwk(body.key)]})
            else:
                if problem := address_problem(url, own):
                    raise LinkError(f"{problem}. Ask again with a code")
                if claimed_org(token) != url:  # before calling that address
                    raise ServiceTokenError("it names another org")
                self.org.peers.check(url, verify)
        except OrgUnreachable as e:
            log.warning("a link request from %s was refused: %s", url, e)
            raise LinkError(
                f"this org cannot read the key of the org at {url}. Check that this address is reachable from "
                "here, or ask again with a code"
            ) from e
        except ServiceTokenError as e:
            raise LinkError(f"this request was not signed by the org at {url}: {e}") from e

        code = new_code() if body.key else ""
        record = RecordIncoming(**body.model_dump(), code_hash=hash_code(body.link_id, code) if code else "")
        try:
            if not body.key:
                other = self.org.link_book.established_with(url)
                if other is not None:
                    raise CommandRejected(f"this org is already linked with {url}: revoke that link first")
            res = self._run("record_incoming", record)
        except CommandRejected as e:
            raise LinkError(str(e)) from e
        self._wait(max(res.position, self.org.store.max_position()))  # the policy is read below
        policy = self._policy()
        if policy is not None and not body.key and self._auto(policy, url):
            link = self.org.link_book.get(body.link_id)
            assert link is not None
            grants = policy.default_grants
            grants = Grants(
                relations=grants.relations,
                connections=[c for c in grants.connections if c.for_app in link.connections],
            )
            try:
                res = self.org.commands.execute(
                    self.system, "links.Link", "accept", AcceptLink(**grants.model_dump()), body.link_id
                )
                self._wait(res.position)
            except CommandRejected as e:  # the request waits for an admin
                log.warning("link %s: the auto-accept policy cannot be applied: %s", body.link_id, e)
        return self.status(body.link_id).model_copy(update={"code": code})

    def _room_for_one_more(self, *, by_code: bool) -> None:
        waiting = [
            r
            for r in self.org.link_book.all()
            if r.direction == "incoming" and r.state == "pending" and r.by_code == by_code
        ]
        if len(waiting) >= MAX_PENDING:
            raise LinkError("too many requests are waiting for an answer in this org: ask its admin to look at them")

    def _policy(self) -> SetLinkPolicy | None:
        with self.org.read_engine.connect() as conn:
            r = conn.execute(select(links_policy)).first()
        if r is None:
            return None
        return SetLinkPolicy(auto_accept=list(r.auto_accept), default_grants=Grants.model_validate(r.default_grants))

    @staticmethod
    def _auto(policy: SetLinkPolicy, url: str) -> bool:
        wanted = {a.rstrip("/") for a in policy.auto_accept}
        return "*" in wanted or url in wanted

    def accept(self, principal: Any, link_id: str, grants: AcceptLink) -> LinkRow:
        res = self.org.commands.execute(principal, "links.Link", "accept", grants, link_id)
        self._wait(res.position)
        link = self.org.link_book.get(link_id)
        assert link is not None
        if link.by_code:
            return self.get(link_id)  # the requester asks by itself: it cannot be called
        try:
            self._call("POST", link.peer_url, f"/links/{link_id}/accepted", json={})
        except LinkError as e:  # the requester asks again later (refresh)
            log.warning("link %s: could not tell %s it was accepted: %s", link_id, link.peer_url, e)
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
        return LinkStatus(id=link_id, state=link.state, grants=link.grants, org_name=self.org.settings.name)

    # -- both sides ---------------------------------------------------------------------

    def revoke(self, principal: Any, link_id: str, reason: str = "") -> LinkRow:
        """Unlink here at once, then tell the peer (which unlinks on its side)."""
        link = self.org.link_book.get(link_id)
        if link is None:
            raise LinkError("unknown link")
        res = self.org.commands.execute(principal, "links.Link", "revoke", {"reason": reason}, link_id)
        self._wait(res.position)
        self._notify(link, f"/links/{link_id}/revoked", {"reason": reason})
        return self.get(link_id)

    def _notify(self, link: LinkRecord, path: str, body: dict[str, Any]) -> None:
        """Tell the peer; while the org runs, a notice that did not reach it is sent again in the
        background (with backoff, for a day) so the peer's side ends too. A peer that cannot be
        called (a link made with a code) asks by itself."""
        if link.peer_key:
            return
        if not self.own_url:  # no retry can help: this org cannot sign as anyone
            log.warning("link %s: %s was not told (%s): this org has no PUBLIC_URL", link.id, link.peer_url, path)
            return
        try:
            self._call("POST", link.peer_url, path, json=body)
            return
        except PeerRefused as e:
            log.warning("link %s: %s did not take the notice (%s): %s", link.id, link.peer_url, path, e)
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
                except PeerRefused as e:
                    log.warning("link %s: %s did not take the notice (%s): %s", link.id, link.peer_url, path, e)
                    return
                except LinkError as e:
                    log.info("link %s: still cannot tell %s: %s", link.id, link.peer_url, e)
                delay = min(delay * 2, 600.0)

        threading.Thread(target=retry, name=f"link-notice-{link.id[:8]}", daemon=True).start()

    def refused_by_target(self, link_id: str, reason: str) -> None:
        res = self._run("refuse", RefuseLink(reason=reason[:2000] or "refused by the target org"), link_id)
        self._wait(res.position)

    def peer_revoked(self, link_id: str, reason: str = "") -> None:
        res = self._run("record_peer_revoked", RecordPeerRevoked(reason=reason), link_id)
        self._wait(res.position)

    def get(self, link_id: str) -> LinkRow:
        with self.org.read_engine.connect() as conn:
            r = conn.execute(select(links_links).where(links_links.c.id == link_id)).first()
        if r is None:
            raise LinkError("unknown link")
        return _row(r)

    # -- lifecycle ---------------------------------------------------------------------

    def follow(self, *, established: bool = True) -> None:
        """Ask the orgs this one is linking with by a code where the links stand: they cannot
        call it. ``established``: also the links already made (one may have been revoked)."""
        for link in self.org.link_book.all():
            if link.direction != "outgoing" or not link.by_code:
                continue
            if link.state == "pending" or (established and link.state == "established"):
                try:
                    self.refresh(link.id)
                except (LinkError, CommandRejected) as e:
                    log.info("link %s: could not ask %s: %s", link.id, link.peer_url, e)

    def _follow_forever(self) -> None:
        last = time.monotonic()
        while not self._stop.wait(FOLLOW_PENDING):
            due = time.monotonic() - last >= FOLLOW_ESTABLISHED
            if due:
                last = time.monotonic()
            try:
                self.follow(established=due)
            except Exception:  # a bad answer or a database hiccup: ask again next time
                log.exception("following the links made with a code failed")

    def start(self) -> None:
        self._stop.clear()
        threading.Thread(target=self._follow_forever, name="links-follow", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()  # ends the notice retries and the follower
