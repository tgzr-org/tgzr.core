"""Identity provider adapters (V3-D12, V3-D33; identity.md "Service principals").

A service (reactor, integration, automation) authenticates with OAuth **client
credentials** at the org's IdP. Creating that confidential client is the job
of an :class:`IdpAdapter`:

- ``tgzr.core`` ships the interface and :class:`ManualIdp` only. With it, the
  org tells the admin what to create at the IdP and the admin gives the org
  the resulting client id.
- An adapter for a specific IdP product is a separate package, discovered
  through the ``tgzr.orgs.idp_adapters`` entry point group and selected with
  the ``IDP_ADAPTER`` setting. Its own credentials go in the org's ``secrets/``.
- The core names and assumes no IdP product. The IdP must support OIDC with
  PKCE for people and client credentials for machines; token exchange
  (RFC 8693) is not used.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import BaseModel, SecretStr

if TYPE_CHECKING:
    from tgzr.orgs.org.settings import OrgSettings

__all__ = [
    "ENTRY_POINT_GROUP",
    "IdpAdapter",
    "IdpAdapterError",
    "IdpClient",
    "ManualIdp",
    "ManualStepRequired",
    "load_adapter",
]

ENTRY_POINT_GROUP = "tgzr.orgs.idp_adapters"


class IdpAdapterError(Exception):
    """The adapter could not do what was asked; the message says what to do."""


class ManualStepRequired(IdpAdapterError):
    """The admin must act at the IdP (ManualIdp): ``instructions`` says how."""

    def __init__(self, instructions: str):
        super().__init__(instructions)
        self.instructions = instructions


class IdpClient(BaseModel):
    """A confidential client with the client_credentials grant."""

    client_id: str
    # The token's ``sub`` for this client; most IdPs use the client id.
    subject: str
    # Shown once to the admin, never stored by the org.
    client_secret: SecretStr | None = None


@runtime_checkable
class IdpAdapter(Protocol):
    name: str

    def create_client(self, name: str, audience: str, client_id: str | None = None) -> IdpClient:
        """Create a confidential client for ``name`` whose tokens have ``audience``."""
        ...

    def delete_client(self, client_id: str) -> None: ...

    def rotate_secret(self, client_id: str) -> IdpClient: ...


class ManualIdp:
    """The admin creates clients at the IdP by hand; the org records them."""

    name = "manual"

    def __init__(self, issuer: str = ""):
        self.issuer = issuer

    def instructions(self, name: str, audience: str) -> str:
        where = f" at {self.issuer}" if self.issuer else ""
        return (
            f"Create a confidential OAuth client for {name!r}{where}:\n"
            "  - grant type: client_credentials (no redirect URI, no user sign-in);\n"
            f"  - access token audience: {audience};\n"
            "  - asymmetrically signed JWT access tokens (RS256/ES256/EdDSA) with a 'kid'.\n"
            "Then give the org its client id (and its token 'sub' if the IdP does not use the "
            "client id as subject), e.g. 'tgzr.orgs.org services create NAME --client-id ID'."
        )

    def create_client(self, name: str, audience: str, client_id: str | None = None) -> IdpClient:
        if not client_id:
            raise ManualStepRequired(self.instructions(name, audience))
        return IdpClient(client_id=client_id, subject=client_id)

    def delete_client(self, client_id: str) -> None:
        """Nothing to call: the admin deletes the client at the IdP."""

    def rotate_secret(self, client_id: str) -> IdpClient:
        raise ManualStepRequired(
            f"Rotate the secret of client {client_id!r} at the IdP, then update the service's configuration."
        )


def load_adapter(settings: OrgSettings) -> IdpAdapter:
    """The adapter named by ``IDP_ADAPTER`` (default ``manual``)."""
    wanted = settings.idp_adapter
    if wanted == ManualIdp.name:
        return ManualIdp(settings.oidc_issuer)
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        if ep.name == wanted:
            factory = ep.load()
            adapter = factory(settings)
            if not isinstance(adapter, IdpAdapter):
                raise IdpAdapterError(f"IdP adapter {wanted!r} ({ep.value}) does not implement IdpAdapter")
            return adapter
    available = sorted({ManualIdp.name, *(ep.name for ep in entry_points(group=ENTRY_POINT_GROUP))})
    raise IdpAdapterError(
        f"IDP_ADAPTER={wanted!r} is not installed (available: {', '.join(available)}); "
        "install its package in the org project, or use 'manual'"
    )
