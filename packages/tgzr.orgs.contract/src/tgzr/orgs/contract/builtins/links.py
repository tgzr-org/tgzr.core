"""The ``links`` builtin's contract: links between orgs (cross-org.md, V3-D25).

Orgs stay isolated and connect only through **links**. Both orgs use the same
OIDC issuer (linking orgs with different issuers is refused); each calls the
other with its own **org identity** (client credentials at that issuer).

The handshake, A requesting a link to B::

    A: links request  -- A's token -->  B: POST /links/requests     (B checks: same issuer)
       Link.Requested (outgoing)            Link.Requested (incoming, pending)
                                         B's admin accepts (or B's auto-accept policy):
                                            Link.Accepted {grants, tuples}
                      <-- B's token --   POST /links/{id}/accepted
       Link.Established

- **B decides what A gets** (:class:`Grants`): relations to the link principal
  ``org:link:<id>``, derived membership (A's members of a group A agreed to
  share become members of a group of B), and service connections for A's apps.
- **A agrees to share** the member lists of ``shared_groups`` when its admin
  sends the request; B can derive membership from those groups only.
- **Unlinking** (``Link.Revoked``) on either side removes, in that event's
  transaction, the link principal's tuples, the derived memberships and the
  service connections.

Both sides use the same link id (A's). The link principal and the derived
roles are access subjects: ``org:link:<id>`` and ``org:link:<id>#<group>``.

``Link.Accepted`` and ``Link.Revoked`` carry ``tuples``: the relation tuples
the link writes (or removes) in the target org (``object#relation@subject``),
applied by the access closure index in the same transaction.

Admins act through the org's ``/links`` routes (or ``tgzr.orgs.org links``),
which run these commands and call the peer org. The ``record_*`` and
``sync_members`` commands are the org's own (system principal).
"""

from __future__ import annotations

import uuid
from typing import Annotated

from pydantic import BaseModel, Field, field_validator
from tgzr.orgs.contract.builtins.access import OBJECT_PATTERN, RELATION_PATTERN
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoParams, QueryRef

__all__ = [
    "GROUP_PATTERN",
    "LINK_TUPLE_EVENTS",
    "LINK_UNTUPLE_EVENTS",
    "POLICY_STREAM_ID",
    "AcceptLink",
    "ConnectionGrant",
    "DerivedGroup",
    "DerivedMemberRow",
    "Grants",
    "IncomingRequest",
    "LinkAccepted",
    "LinkEstablished",
    "LinkGrant",
    "LinkMembersSynced",
    "LinkRefused",
    "LinkRequested",
    "LinkRevoked",
    "LinkRow",
    "LinkStatus",
    "PolicySet",
    "RecordEstablished",
    "RecordIncoming",
    "RecordOutgoing",
    "RecordPeerRevoked",
    "RefuseLink",
    "RequestLink",
    "RevokeLink",
    "SetLinkPolicy",
    "SharedMembers",
    "SyncMembers",
    "accept",
    "derived_members",
    "link_tuples",
    "links",
    "policy",
    "record_established",
    "record_incoming",
    "record_outgoing",
    "record_peer_revoked",
    "refuse",
    "revoke",
    "set_policy",
    "sync_members",
]

# A group name (``compositors``, ``vendor-compositors``): what follows ``group:``.
GROUP_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
APP_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
LINK_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]*$"  # a uuid in practice: never '/' or '#' (it lands in tuples)
GroupName = Annotated[str, Field(pattern=GROUP_PATTERN, max_length=100)]
AppName = Annotated[str, Field(pattern=APP_PATTERN, max_length=100)]
POLICY_STREAM_ID = str(uuid.uuid5(uuid.UUID("0b6f1f62-52a4-4f0e-8d55-6c1e2f3a4b5c"), "links.Policy"))


def _norm_url(value: object) -> object:
    return value.strip().rstrip("/") if isinstance(value, str) else value


# -- what a target org grants -------------------------------------------------------------


class LinkGrant(BaseModel):
    """A relation the target org gives the link principal ``org:link:<id>``."""

    object: str = Field(pattern=OBJECT_PATTERN, max_length=300, examples=["entity:8c0e"])
    relation: str = Field(pattern=RELATION_PATTERN, max_length=100, examples=["contributor"])


class DerivedGroup(BaseModel):
    """A's members in A's group ``remote_group`` become members of this org's group ``local_group``."""

    remote_group: str = Field(pattern=GROUP_PATTERN, max_length=100, examples=["compositors"])
    local_group: str = Field(pattern=GROUP_PATTERN, max_length=100, examples=["vendor-compositors"])


class ConnectionGrant(BaseModel):
    """A's app ``for_app`` may get this org's tokens for A's members (service connections)."""

    for_app: str = Field(pattern=APP_PATTERN, max_length=100, examples=["points_client"])


class Grants(BaseModel):
    relations: list[LinkGrant] = Field(default_factory=list[LinkGrant])
    derived_membership: list[DerivedGroup] = Field(default_factory=list[DerivedGroup])
    connections: list[ConnectionGrant] = Field(default_factory=list[ConnectionGrant])


def link_tuples(link_id: str, grants: Grants) -> list[str]:
    """The tuples a link writes in the target org: its relations to ``org:link:<id>``,
    and ``group:<local>#member@org:link:<id>#<remote>`` for each derived group."""
    principal = f"org:link:{link_id}"
    out = [f"{g.object}#{g.relation}@{principal}" for g in grants.relations]
    out += [f"group:{d.local_group}#member@{principal}#{d.remote_group}" for d in grants.derived_membership]
    return list(dict.fromkeys(out))


# -- events ---------------------------------------------------------------------------------


class LinkRequested(DomainEvent):
    """A link request: sent by this org (``outgoing``) or received (``incoming``).

    ``shared_groups``: the requesting org's groups whose member lists its admin
    agreed to share. ``connections``: the requesting org's apps asking for
    service connections. ``peer_subject``: for an incoming request, the
    requesting org's client subject (from its token)."""

    TOPIC = "links.Link.Requested"
    direction: str  # outgoing, incoming
    peer_url: str
    peer_name: str = ""
    peer_issuer: str
    peer_subject: str | None = None
    message: str = ""
    shared_groups: list[str] = Field(default_factory=list[str])
    connections: list[str] = Field(default_factory=list[str])
    requested_by: str = ""


class LinkAccepted(DomainEvent):
    """The target org accepted an incoming request with these grants (``auto``: by its policy)."""

    TOPIC = "links.Link.Accepted"
    grants: Grants
    tuples: list[str] = Field(default_factory=list[str])
    auto: bool = False


class LinkEstablished(DomainEvent):
    """The requesting org learned that the target accepted (its grants, its client subject)."""

    TOPIC = "links.Link.Established"
    peer_subject: str
    peer_name: str = ""
    grants: Grants


class LinkRefused(DomainEvent):
    TOPIC = "links.Link.Refused"
    reason: str = ""


class LinkRevoked(DomainEvent):
    """Unlinked, by this org (``by="local"``) or by the peer (``by="peer"``). ``tuples``:
    the link's tuples removed in the same transaction (empty on the requesting side)."""

    TOPIC = "links.Link.Revoked"
    by: str
    reason: str = ""
    tuples: list[str] = Field(default_factory=list[str])


class LinkMembersSynced(DomainEvent):
    """The current members of a shared group of the linked org (a full set, written when it changes)."""

    TOPIC = "links.Link.MembersSynced"
    remote_group: str
    subjects: list[str]  # ``<issuer>|<subject>``


class PolicySet(DomainEvent):
    """Which incoming requests are accepted at once, and with what (cross-org.md "Auto-accept policy")."""

    TOPIC = "links.Policy.Set"
    auto_accept: list[str]  # org URLs, client subjects, or "*"
    default_grants: Grants


# Events whose ``tuples`` the access closure writes, and removes.
LINK_TUPLE_EVENTS = frozenset({LinkAccepted.TOPIC})
LINK_UNTUPLE_EVENTS = frozenset({LinkRevoked.TOPIC})

# -- commands --------------------------------------------------------------------------------


class RequestLink(BaseModel):
    """An admin of the requesting org asks ``target_url`` for a link. Sending it is
    the admin's approval to share the member lists of ``shared_groups``."""

    target_url: str = Field(min_length=8, max_length=500, examples=["https://p.tgzr.net"])
    message: str = Field(default="", max_length=2000)
    shared_groups: list[GroupName] = Field(default_factory=list, max_length=100)
    connections: list[AppName] = Field(
        default_factory=list, max_length=100, description="Apps asking for service connections"
    )

    _url = field_validator("target_url", mode="before")(_norm_url)

    @field_validator("shared_groups", "connections")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        import re

        for v in value:
            if not re.match(GROUP_PATTERN, v):
                raise ValueError(f"invalid name {v!r}")
        return sorted(set(value))


class RecordOutgoing(RequestLink):
    """The org records its own request before sending it."""

    link_id: str
    peer_issuer: str
    peer_name: str = ""


class IncomingRequest(BaseModel):
    """The body of ``POST /links/requests`` (sent by the requesting org)."""

    link_id: str = Field(min_length=8, max_length=64, pattern=LINK_ID_PATTERN)
    requester_url: str = Field(min_length=8, max_length=500)
    requester_name: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=2000)
    shared_groups: list[GroupName] = Field(default_factory=list, max_length=100)
    connections: list[AppName] = Field(default_factory=list, max_length=100)

    _url = field_validator("requester_url", mode="before")(_norm_url)


class RecordIncoming(IncomingRequest):
    peer_issuer: str
    peer_subject: str


class AcceptLink(Grants):
    """The target org's admin accepts with these grants."""


class RefuseLink(BaseModel):
    reason: str = Field(default="", max_length=2000)


class RevokeLink(BaseModel):
    reason: str = Field(default="", max_length=2000)


class RecordEstablished(BaseModel):
    peer_subject: str
    peer_name: str = ""
    grants: Grants


class RecordPeerRevoked(BaseModel):
    reason: str = ""


class SyncMembers(BaseModel):
    remote_group: str = Field(pattern=GROUP_PATTERN)
    subjects: list[str]


class SetLinkPolicy(BaseModel):
    auto_accept: list[str] = Field(default_factory=list[str], description="Org URLs, client subjects, or '*'")
    default_grants: Grants = Field(default_factory=Grants)


record_outgoing = CommandRef[RecordOutgoing]("links.Link.record_outgoing", creates=True)
record_incoming = CommandRef[RecordIncoming]("links.Link.record_incoming", creates=True)
accept = CommandRef[AcceptLink]("links.Link.accept")
refuse = CommandRef[RefuseLink]("links.Link.refuse")
revoke = CommandRef[RevokeLink]("links.Link.revoke")
record_established = CommandRef[RecordEstablished]("links.Link.record_established")
record_peer_revoked = CommandRef[RecordPeerRevoked]("links.Link.record_peer_revoked")
sync_members = CommandRef[SyncMembers]("links.Link.sync_members")
set_policy = CommandRef[SetLinkPolicy]("links.Policy.set", creates=True)

# -- queries ---------------------------------------------------------------------------------


class LinkRow(BaseModel):
    id: str
    direction: str
    state: str  # pending, established, refused, revoked
    peer_url: str
    peer_name: str
    peer_issuer: str
    peer_subject: str | None = None
    message: str = ""
    shared_groups: list[str] = Field(default_factory=list[str])
    connections: list[str] = Field(default_factory=list[str])
    grants: Grants = Field(default_factory=Grants)
    reason: str = ""


class LinkStatus(BaseModel):
    """``GET /links/{id}`` for the peer org: where the link stands on this side."""

    id: str
    state: str
    grants: Grants
    org_subject: str  # this org's own client subject
    org_name: str = ""
    # This org's own access token for the asking org's audience: it binds ``org_subject`` to a
    # real client of the shared issuer (the asking org verifies it before trusting the subject).
    proof: str | None = None


class SharedMembers(BaseModel):
    """``GET /links/{id}/members``: the members of the groups this org agreed to share."""

    groups: dict[str, list[str]]  # group -> ``<issuer>|<subject>``


class DerivedMemberRow(BaseModel):
    link_id: str
    remote_group: str
    subject: str


links = QueryRef[NoParams, list[LinkRow]]("links.links")
policy = QueryRef[NoParams, SetLinkPolicy]("links.policy")
derived_members = QueryRef[NoParams, list[DerivedMemberRow]]("links.derived_members")
