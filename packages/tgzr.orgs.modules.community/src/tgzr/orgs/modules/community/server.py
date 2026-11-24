"""community, org side (needs ``tgzr.orgs.modules.community[org]``): configure the org for community usage."""

from tgzr.orgs.org.modules import EdgeInfo, Module

from ._version import __version__
from .contract import NICE_APPS, NICE_CLIENT


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's tgzr.edge.nice_client gets the community NiceApps, at the client's own
    version: platform packages are released together (V3-D3), so the apps of a release are
    exactly the ones its client was tested with."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{app}=={edge.client_version}" for app in NICE_APPS]


module = Module(
    namespace="community",
    version=__version__,
    publisher="platform",  # first-party, like directory and tasks
    description="Configure the Org for community usage.",
    edge_requirements=edge_requirements,
)
