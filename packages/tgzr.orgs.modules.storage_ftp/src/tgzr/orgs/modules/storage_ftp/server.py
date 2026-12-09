"""The org side of the FTP storage type (V3-D63): the type, its credentials (the password,
since FTP has nothing short-lived), and its backend on every member's client."""

from __future__ import annotations

from tgzr.orgs.modules.storage.contract import Credentials
from tgzr.orgs.modules.storage.server import StorageTypeProvider
from tgzr.orgs.org.modules import EdgeInfo, Module, ModuleContext

from ._version import __version__
from .contract import FTP, FtpConfig

__all__ = ["module"]

NICE_CLIENT = "tgzr.edge.nice_client"
BACKEND = "tgzr.edge.storage.ftp"


def issue(config: FtpConfig, ctx: ModuleContext, who: str) -> Credentials:
    """The account's password, read from the org secret."""
    return Credentials(values={"password": ctx.secret(config.password)})


def edge_requirements(edge: EdgeInfo) -> list[str]:
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{BACKEND}=={edge.client_version}"]


module = Module(
    namespace="storage_ftp",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2.1,<3",
    description="The FTP storage type (V3-D63)",
    requires=("storage",),
    contributes={"storage.types": [StorageTypeProvider(FTP, issue)]},
    edge_requirements=edge_requirements,
)
