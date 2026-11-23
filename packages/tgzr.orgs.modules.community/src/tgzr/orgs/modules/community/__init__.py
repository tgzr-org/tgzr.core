"""Community tgzr org module."""

from tgzr.orgs.org.modules import EdgeInfo, Module

from ._version import __version__

NICE_CLIENT = "tgzr.edge.nice_client"

# NiceApps installed in every member's tgzr.edge.nice_client.
NICE_APPS: tuple[str, ...] = (
    "tgzr.edge.nice_apps.example_motd_widget>=0.200",
    "tgzr.edge.nice_apps.home_screen>=0.201",
    "tgzr.edge.nice_apps.orgs_connections>=0.201",
    "tgzr.edge.nice_apps.hub>=0.200",
)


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
