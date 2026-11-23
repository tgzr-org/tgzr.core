"""community, org side (needs ``tgzr.orgs.modules.community[org]``): configure the org for community usage."""

from tgzr.orgs.org.modules import EdgeInfo, Module

from ._version import __version__
from .contract import NICE_APPS, NICE_CLIENT


def edge_requirements(edge: EdgeInfo) -> list[str]:
    if edge.client_name == NICE_CLIENT:
        return list(NICE_APPS)
    return []


module = Module(
    namespace="community",
    version=__version__,
    publisher="platform",  # first-party, like directory and tasks
    description="Configure the Org for community usage.",
    edge_requirements=edge_requirements,
)
