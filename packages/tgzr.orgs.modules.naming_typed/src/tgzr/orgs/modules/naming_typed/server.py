"""The org side of the example naming scheme ``typed`` (V3-D64): the scheme's name, and its
client package on every member's client."""

from __future__ import annotations

from tgzr.orgs.modules.naming.server import SchemeProvider
from tgzr.orgs.org.modules import EdgeInfo, Module

from ._version import __version__

__all__ = ["TYPED", "module"]

NICE_CLIENT = "tgzr.edge.nice_client"
CLIENT_PACKAGE = "tgzr.edge.naming.typed"

TYPED = SchemeProvider(
    "typed",
    "Types and codes",
    description="Each entity's folder is <type>_<code> (shot_SH010): siblings of different types may share a code",
)


def edge_requirements(edge: EdgeInfo) -> list[str]:
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{CLIENT_PACKAGE}=={edge.client_version}"]


module = Module(
    namespace="naming_typed",
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=2.2,<3",
    description="The example naming scheme typed: <type>_<code> folders (V3-D64)",
    requires=("naming",),
    contributes={"naming.schemes": [TYPED]},
    edge_requirements=edge_requirements,
)
