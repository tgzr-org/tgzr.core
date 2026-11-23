"""The ``/links`` routes (cross-org.md "The link handshake").

**Admins of this org** (a member's token; ``links:admin``):

- ``POST /links`` (:class:`RequestLink`): ask another org for a link;
- ``POST /links/{id}/accept`` (:class:`AcceptLink`), ``/refuse``, ``/revoke``,
  ``/refresh`` (ask the peer where a pending request stands).

**The peer org** (its org identity's token, validated against this org's issuer;
an org using another issuer is refused):

- ``POST /links/requests`` (:class:`IncomingRequest`): a request for a link;
- ``GET /links/{id}``: where the link stands here (:class:`LinkStatus`);
- ``POST /links/{id}/accepted``: the target accepted (confirmed by asking it);
- ``POST /links/{id}/revoked``: the peer unlinked;
- ``GET /links/{id}/members`` and ``/members/stream`` (SSE): the members of the
  groups this org agreed to share, for the target's derived membership.
"""

import time
from collections.abc import Iterator
from typing import Annotated, Any

import anyio
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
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
    SharedMembers,
)
from tgzr.orgs.org.auth import AuthError, Forbidden, Principal
from tgzr.orgs.org.builtin.links import PERM_ADMIN, LinkError, LinkRecord

_bearer = HTTPBearer(auto_error=False)


class PeerRevoked(BaseModel):
    reason: str = ""


def add_links_routes(app: FastAPI, org: Any, authenticate: Any) -> None:
    Auth = Annotated[Principal, authenticate]

    def peer_claims(creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> dict[str, Any]:
        if creds is None or creds.scheme.lower() != "bearer":
            raise AuthError("missing bearer token")
        return org.authenticator.verify(creds.credentials)

    Peer = Annotated[dict[str, Any], Depends(peer_claims)]

    def fail(e: LinkError) -> HTTPException:
        return HTTPException(409, str(e))

    def own_link(link_id: str, claims: dict[str, Any]) -> LinkRecord:
        """The link whose peer is the caller (its issuer and client subject)."""
        link = org.link_book.get(link_id)
        if link is None or link.peer_subject != str(claims["sub"]) or link.peer_issuer != str(claims["iss"]):
            raise Forbidden("links:peer", f"org:link:{link_id}")
        return link

    # -- admins -----------------------------------------------------------------------

    @app.post("/links", tags=["links"], response_model=LinkRow, operation_id="links_request")
    def request_link(body: RequestLink, p: Auth) -> LinkRow:
        """Ask another org for a link. Sending it approves sharing ``shared_groups``' members."""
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
    def incoming(body: IncomingRequest, claims: Peer) -> LinkStatus:
        """A request for a link, from another org using this org's issuer."""
        try:
            return org.links.incoming(claims, body)
        except LinkError as e:
            raise fail(e) from None

    @app.get("/links/{link_id}", tags=["links"], response_model=LinkStatus, operation_id="links_status")
    def status(link_id: str, claims: Peer) -> LinkStatus:
        own_link(link_id, claims)
        return org.links.status(link_id)

    @app.post("/links/{link_id}/accepted", tags=["links"], operation_id="links_accepted")
    def accepted(link_id: str, claims: Peer) -> dict[str, str]:
        try:
            org.links.peer_accepted(link_id, claims)
        except LinkError as e:
            raise fail(e) from None
        return {"state": "established"}

    @app.post("/links/{link_id}/revoked", tags=["links"], operation_id="links_revoked")
    def revoked(link_id: str, body: PeerRevoked, claims: Peer) -> dict[str, str]:
        link = org.link_book.get(link_id)
        if link is not None and link.direction == "outgoing" and link.state == "pending":
            # A refused (or revoked) request: its target's identity is not recorded yet, so this
            # org asks the target itself, over the URL it sent the request to.
            try:
                return {"state": org.links.refresh(link_id).state}
            except LinkError as e:
                raise fail(e) from None
        own_link(link_id, claims)
        org.links.peer_revoked(link_id, body.reason)
        return {"state": "revoked"}

    def shared_link(link_id: str, claims: dict[str, Any]) -> LinkRecord:
        link = own_link(link_id, claims)
        if link.direction != "outgoing" or link.state != "established":
            raise Forbidden("links:peer", f"org:link:{link_id}")
        return link

    @app.get("/links/{link_id}/members", tags=["links"], response_model=SharedMembers, operation_id="links_members")
    def members(link_id: str, claims: Peer) -> SharedMembers:
        """The members of the groups this org agreed to share (and the target derives)."""
        return org.links.shared_members(shared_link(link_id, claims))

    @app.get("/links/{link_id}/members/stream", tags=["links"], operation_id="links_members_stream")
    async def members_stream(link_id: str, claims: Peer) -> StreamingResponse:
        link = shared_link(link_id, claims)
        expires = float(claims.get("exp", 0)) or None

        def allowed() -> bool:
            # The peer reconnects with a fresh token (and a full resync) once this one expires.
            if expires is not None and time.time() >= expires:
                return False
            current = org.link_book.get(link_id)
            return current is not None and current.state == "established"

        async def frames() -> Any:
            it: Iterator[str] = org.links.members_stream(link, allowed)
            while True:
                frame = await anyio.to_thread.run_sync(next, it, None)
                if frame is None:
                    return
                yield frame

        return StreamingResponse(
            frames(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )
