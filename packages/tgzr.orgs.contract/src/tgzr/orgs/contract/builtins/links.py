"""The ``links`` builtin's contract: links between orgs (cross-org.md, V3-D25, V3-D38, V3-D90).

Orgs stay isolated and connect only through **links**, which let an org act **as an
org** in another org. Both orgs use the same OIDC issuer (linking orgs with different
issuers is refused: it is how a person is the same one in both).

**An org is its public address.** It calls the other org with short tokens signed with its own
key. The admin who asks for a link chooses how the target org recognizes them:

- **by address** (the default): the target reads the key at the requesting org's address;
- **with a code** (``by_code``), when the target cannot reach the requesting org: the request
  carries the key, the target answers with a code, and the target's admin must type the code the
  requesting org's admin tells them (:attr:`AcceptLink.code`). The key is then kept with the link.

The handshake, the requesting org asking the target org for a link::

    requesting org -- own token -->  target org: POST /links/requests
       Link.Requested (outgoing)          checks the same issuer and the token's key
                                          Link.Requested (incoming, pending)
       Link.CodeGiven (with a code)  <--  the code, in the answer
                                       the target's admin accepts (or its auto-accept policy,
                                       by address only):
                                          Link.Accepted {grants, tuples}
                   <-- target's token --  POST /links/{id}/accepted (with a code: the
       Link.Established                   requesting org asks by itself instead)

- **The target decides what the requesting org gets** (:class:`Grants`): relations to
  the link principal ``org:link:<id>``, and service connections for its apps.
- **Unlinking** (``Link.Revoked``) on either side removes, in that event's transaction,
  the link principal's tuples and the service connections.
- **People are not linked** (V3-D38): a person from another org is invited like any member,
  or joins an org with open membership.

Both sides use the same link id (the requesting org's). The link principal is the access
subject ``org:link:<id>``.

``Link.Accepted`` and ``Link.Revoked`` carry ``tuples``: the relation tuples the link
writes (or removes) in the target org (``object#relation@subject``), applied by the
access closure index in the same transaction.

Admins act through the org's ``/links`` routes, which run these commands and call the
peer org. The ``record_*`` commands are the org's own (system principal).
"""

from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, field_validator
from tgzr.orgs.contract.builtins.access import OBJECT_PATTERN, RELATION_PATTERN
from tgzr.orgs.contract.events import DomainEvent
from tgzr.orgs.contract.refs import CommandRef, NoParams, QueryRef

__all__ = [
    "LINK_TUPLE_EVENTS",
    "LINK_UNTUPLE_EVENTS",
    "POLICY_STREAM_ID",
    "AcceptLink",
    "ConnectionGrant",
    "Grants",
    "IncomingRequest",
    "LinkAccepted",
    "LinkCodeGiven",
    "LinkEstablished",
    "LinkGrant",
    "LinkRefused",
    "LinkRequested",
    "LinkRevoked",
    "LinkRow",
    "LinkStatus",
    "PolicySet",
    "RecordCode",
    "RecordEstablished",
    "RecordIncoming",
    "RecordOutgoing",
    "RecordPeerRevoked",
    "RefuseLink",
    "RequestLink",
    "RevokeLink",
    "SetLinkPolicy",
    "accept",
    "link_tuples",
    "links",
    "policy",
    "record_code",
    "record_established",
    "record_incoming",
    "record_outgoing",
    "record_peer_revoked",
    "refuse",
    "revoke",
    "set_policy",
]

APP_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
LINK_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9-]*$"  # a uuid in practice: never '/' or '#' (it lands in tuples)
AppName = Annotated[str, Field(pattern=APP_PATTERN, max_length=100)]
POLICY_STREAM_ID = str(uuid.uuid5(uuid.UUID("0b6f1f62-52a4-4f0e-8d55-6c1e2f3a4b5c"), "links.Policy"))


def _norm_url(value: object) -> object:
    return value.strip().rstrip("/") if isinstance(value, str) else value


def _org_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises when it is not a number
        ok = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None
        ok = ok and not parts.query and not parts.fragment and value.isprintable() and " " not in value
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("an org's address looks like https://org.example")
    return value


OrgUrl = Annotated[str, Field(max_length=500), BeforeValidator(_norm_url), AfterValidator(_org_url)]
OrgKey = Annotated[str, Field(pattern=r"^([A-Za-z0-9_-]{43})?$")]  # Ed25519 public key, base64url; or none


# -- what a target org grants -------------------------------------------------------------


class LinkGrant(BaseModel):
    """A relation the target org gives the link principal ``org:link:<id>``."""

    object: str = Field(pattern=OBJECT_PATTERN, max_length=300, examples=["entity:8c0e"])
    relation: str = Field(pattern=RELATION_PATTERN, max_length=100, examples=["contributor"])


class ConnectionGrant(BaseModel):
    """The requesting org's app ``for_app`` may get this org's tokens for its users (service connections)."""

    for_app: str = Field(pattern=APP_PATTERN, max_length=100, examples=["points_client"])


class Grants(BaseModel):
    relations: list[LinkGrant] = Field(default_factory=list[LinkGrant])
    connections: list[ConnectionGrant] = Field(default_factory=list[ConnectionGrant])


def link_tuples(link_id: str, grants: Grants) -> list[str]:
    """The tuples a link writes in the target org: its relations to ``org:link:<id>``."""
    principal = f"org:link:{link_id}"
    return list(dict.fromkeys(f"{g.object}#{g.relation}@{principal}" for g in grants.relations))


# -- events ---------------------------------------------------------------------------------


class LinkRequested(DomainEvent):
    """A link request: sent by this org (``outgoing``) or received (``incoming``).

    ``connections``: the requesting org's apps asking for service connections.
    ``peer_issuer``: where the people of both orgs sign in. ``peer_subject``: who the peer acts
    as, its address. ``by_code``: the target cannot reach the requesting org, whose key came with
    the request (``peer_key``, incoming only) and is trusted once the admin typed the code
    (``code_hash``, incoming only)."""

    TOPIC = "links.Link.Requested"
    direction: str  # outgoing, incoming
    peer_url: str
    peer_name: str = ""
    peer_issuer: str
    peer_subject: str | None = None
    message: str = ""
    connections: list[str] = Field(default_factory=list[str])
    requested_by: str = ""
    by_code: bool = False
    peer_key: str = ""
    code_hash: str = ""


class LinkCodeGiven(DomainEvent):
    """The target org's answer to a request with a code: the code this org's admin tells the
    target's admin."""

    TOPIC = "links.Link.CodeGiven"
    code: str


class LinkAccepted(DomainEvent):
    """The target org accepted an incoming request with these grants (``auto``: by its policy)."""

    TOPIC = "links.Link.Accepted"
    grants: Grants
    tuples: list[str] = Field(default_factory=list[str])
    auto: bool = False


class LinkEstablished(DomainEvent):
    """The requesting org learned that the target accepted, with these grants (``peer_subject``:
    its address)."""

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


class PolicySet(DomainEvent):
    """Which incoming requests are accepted at once, and with what (cross-org.md "Auto-accept policy")."""

    TOPIC = "links.Policy.Set"
    auto_accept: list[str]  # org URLs, or "*"
    default_grants: Grants


# Events whose ``tuples`` the access closure writes, and removes.
LINK_TUPLE_EVENTS = frozenset({LinkAccepted.TOPIC})
LINK_UNTUPLE_EVENTS = frozenset({LinkRevoked.TOPIC})

# -- commands --------------------------------------------------------------------------------


class RequestLink(BaseModel):
    """An admin of the requesting org asks ``target_url`` for a link."""

    target_url: OrgUrl = Field(examples=["https://p.tgzr.net"])
    message: str = Field(default="", max_length=2000)
    connections: list[AppName] = Field(
        default_factory=list, max_length=100, description="Apps asking for service connections"
    )
    by_code: bool = Field(
        default=False,
        description="The target cannot reach this org: its admin confirms the request with a code",
    )

    @field_validator("connections")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        return sorted(set(value))


class RecordOutgoing(RequestLink):
    """The org records its own request before sending it."""

    link_id: str
    peer_issuer: str
    peer_name: str = ""


class IncomingRequest(BaseModel):
    """The body of ``POST /links/requests`` (sent by the requesting org)."""

    link_id: str = Field(min_length=8, max_length=64, pattern=LINK_ID_PATTERN)
    requester_url: OrgUrl
    requester_name: str = Field(default="", max_length=200)
    issuer: str = Field(max_length=500, description="Where the requesting org's people sign in")
    key: OrgKey = Field(
        default="", description="The requesting org's public key, to be confirmed with a code. Empty: by address"
    )
    message: str = Field(default="", max_length=2000)
    connections: list[AppName] = Field(default_factory=list, max_length=100)


class RecordIncoming(IncomingRequest):
    code_hash: str = ""


class RecordCode(BaseModel):
    code: str = Field(min_length=1, max_length=40)


class AcceptLink(Grants):
    """The target org's admin accepts with these grants."""

    code: str = Field(default="", max_length=40, description="For a request with a code: what the other admin says")


class RefuseLink(BaseModel):
    reason: str = Field(default="", max_length=2000)


class RevokeLink(BaseModel):
    reason: str = Field(default="", max_length=2000)


class RecordEstablished(BaseModel):
    peer_name: str = ""
    grants: Grants


class RecordPeerRevoked(BaseModel):
    reason: str = ""


class SetLinkPolicy(BaseModel):
    auto_accept: list[str] = Field(default_factory=list[str], description="Org URLs, or '*'")
    default_grants: Grants = Field(default_factory=Grants)


record_outgoing = CommandRef[RecordOutgoing]("links.Link.record_outgoing", creates=True)
record_incoming = CommandRef[RecordIncoming]("links.Link.record_incoming", creates=True)
record_code = CommandRef[RecordCode]("links.Link.record_code")
accept = CommandRef[AcceptLink]("links.Link.accept")
refuse = CommandRef[RefuseLink]("links.Link.refuse")
revoke = CommandRef[RevokeLink]("links.Link.revoke")
record_established = CommandRef[RecordEstablished]("links.Link.record_established")
record_peer_revoked = CommandRef[RecordPeerRevoked]("links.Link.record_peer_revoked")
set_policy = CommandRef[SetLinkPolicy]("links.Policy.set", creates=True)

# -- queries ---------------------------------------------------------------------------------


class LinkRow(BaseModel):
    id: str
    direction: str
    state: str  # pending, established, refused, revoked
    peer_url: str
    peer_name: str
    peer_issuer: str
    message: str = ""
    connections: list[str] = Field(default_factory=list[str])
    grants: Grants = Field(default_factory=Grants)
    reason: str = ""
    by_code: bool = False
    code: str = ""  # a pending outgoing request's: to tell the target's admin


class LinkStatus(BaseModel):
    """``GET /links/{id}`` for the peer org: where the link stands on this side."""

    id: str
    state: str
    grants: Grants
    org_name: str = ""
    code: str = ""  # only in the answer to a request with a code


links = QueryRef[NoParams, list[LinkRow]]("links.links")
policy = QueryRef[NoParams, SetLinkPolicy]("links.policy")
