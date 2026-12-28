"""The ``/links`` routes (cross-org.md "The link handshake").

**Admins of this org** (a member's token; ``links:admin``):

- ``POST /links`` (:class:`RequestLink`): ask another org for a link;
- ``POST /links/{id}/accept`` (:class:`AcceptLink`), ``/refuse``, ``/revoke``,
  ``/refresh`` (ask the peer where a pending request stands).

**The peer org** (a token it signed with its own key, V3-D90; no account is needed to
ask for a link):

- ``POST /links/requests`` (:class:`IncomingRequest`): a request for a link;
- ``GET /links/{id}``: where the link stands here (:class:`LinkStatus`);
- ``POST /links/{id}/accepted``: the target accepted (this org then asks it);
- ``POST /links/{id}/revoked``: the peer unlinked (or refused a pending request).
"""

from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from tgzr.orgs.contract.builtins.links import (
    AcceptLink,
    IncomingRequest,
    LinkRow,
    LinkStatus,
    RefuseLink,
    RequestLink,
    RevokeLink,
)
from tgzr.orgs.org.auth import AuthError, Principal
from tgzr.orgs.org.builtin.links import PERM_ADMIN, LinkError

_bearer = HTTPBearer(auto_error=False)


class PeerRevoked(BaseModel):
    reason: str = ""


def add_links_routes(app: FastAPI, org: Any, authenticate: Any) -> None:
    Auth = Annotated[Principal, authenticate]

    def peer_token(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> str:
        """The caller's token, not checked yet: with which key depends on the link."""
        if creds is None or creds.scheme.lower() != "bearer":
            raise AuthError("missing bearer token")
        return creds.credentials

    PeerToken = Annotated[str, Depends(peer_token)]

    def fail(e: LinkError) -> HTTPException:
        return HTTPException(409, str(e))

    # -- admins -----------------------------------------------------------------------

    @app.post("/links", tags=["links"], response_model=LinkRow, operation_id="links_request")
    def request_link(body: RequestLink, p: Auth) -> LinkRow:
        """Ask another org for a link (this org will act as an org there, V3-D38)."""
        try:
            return org.links.request(p, body)
        except LinkError as e:
            raise fail(e) from None

    @app.post("/links/{link_id}/accept", tags=["links"], response_model=LinkRow, operation_id="links_accept")
    def accept_link(link_id: str, body: AcceptLink, p: Auth) -> LinkRow:
        try:
            return org.links.accept(p, link_id, body)
        except LinkError as e:
            raise fail(e) from None

    @app.post("/links/{link_id}/refuse", tags=["links"], response_model=LinkRow, operation_id="links_refuse")
    def refuse_link(link_id: str, body: RefuseLink, p: Auth) -> LinkRow:
        try:
            return org.links.refuse(p, link_id, body.reason)
        except LinkError as e:
            raise fail(e) from None

    @app.post("/links/{link_id}/revoke", tags=["links"], response_model=LinkRow, operation_id="links_revoke")
    def revoke_link(link_id: str, body: RevokeLink, p: Auth) -> LinkRow:
        try:
            return org.links.revoke(p, link_id, body.reason)
        except LinkError as e:
            raise fail(e) from None

    @app.post("/links/{link_id}/refresh", tags=["links"], response_model=LinkRow, operation_id="links_refresh")
    def refresh_link(link_id: str, p: Auth) -> LinkRow:
        org._access_check(p, PERM_ADMIN, "org:self")
        try:
            return org.links.refresh(link_id)
        except LinkError as e:
            raise fail(e) from None

    # -- the peer org ------------------------------------------------------------------------

    @app.post("/links/requests", tags=["links"], response_model=LinkStatus, operation_id="links_incoming")
    def incoming(body: IncomingRequest, token: PeerToken) -> LinkStatus:
        """A request for a link, from another org whose people use this org's issuer."""
        try:
            return org.links.incoming(token, body)
        except LinkError as e:
            raise fail(e) from None

    @app.get("/links/{link_id}", tags=["links"], response_model=LinkStatus, operation_id="links_status")
    def status(link_id: str, token: PeerToken) -> LinkStatus:
        org.links.peer_of(link_id, token)
        return org.links.status(link_id)

    @app.post("/links/{link_id}/accepted", tags=["links"], operation_id="links_accepted")
    def accepted(link_id: str, token: PeerToken) -> dict[str, str]:
        org.links.peer_of(link_id, token)
        try:
            return {"state": org.links.refresh(link_id).state}  # with which grants: the target says it
        except LinkError as e:
            raise fail(e) from None

    @app.post("/links/{link_id}/revoked", tags=["links"], operation_id="links_revoked")
    def revoked(link_id: str, body: PeerRevoked, token: PeerToken) -> dict[str, str]:
        link = org.links.peer_of(link_id, token)
        if link.direction == "outgoing" and link.state == "pending":  # the target refused the request
            org.links.refused_by_target(link_id, body.reason)
            return {"state": "refused"}
        org.links.peer_revoked(link_id, body.reason)
        return {"state": "revoked"}
