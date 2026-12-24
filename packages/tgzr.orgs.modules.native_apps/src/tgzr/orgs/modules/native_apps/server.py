"""The org side: the settings key and the app for every member (V3-D61). No aggregates,
events, tables or migrations: the org's ``settings`` builtin stores, folds and checks the
values."""

from __future__ import annotations

from tgzr.orgs.org.modules import EdgeInfo, Module
from tgzr.orgs.org.modules.api import SettingsKey

from . import contract
from ._version import __version__

__all__ = ["module"]

NICE_CLIENT = "tgzr.edge.nice_client"
APP = "tgzr.edge.nice_apps.native_apps"


def edge_requirements(edge: EdgeInfo) -> list[str]:
    """Every member's client gets Native Apps, at the client's own version (V3-D3)."""
    if edge.client_name != NICE_CLIENT:
        return []
    return [f"{APP}=={edge.client_version}"]


module = Module(
    namespace=contract.NAMESPACE,
    version=__version__,  # the lockstep version (V3-D3)
    publisher="platform",
    org_api=">=3,<4",
    description="Native Apps: the settings of the native apps members run (Blender...), and the app",
    settings=[
        SettingsKey(
            contract.settings,
            title="Native apps",
            description="Per app: the version and its Python packages and environment variables; "
            "per file extension: the app opening it",
        )
    ],
    edge_requirements=edge_requirements,
)
