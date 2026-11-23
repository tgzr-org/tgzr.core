"""Orgs Connections app plugin for tgzr.edge.nice_client.

Lists the (org, client) connections of the tgzr home, adds and removes
them, and opens another org's client from inside this one. The logic is in
:mod:`.connections` (no UI), the app in :mod:`.app`.
"""

from tgzr.edge.nice_apps.orgs_connections.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.orgs_connections._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["OrgsConnectionsPlugin", "app"]


class OrgsConnectionsPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
