"""The hub: find and install apps for the TGZR desktop (D70).

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    hub = "tgzr.edge.nice_apps.hub:HubPlugin"

The app is in :mod:`.app`, where its products come from in :mod:`.source`.
"""

from tgzr.edge.nice_apps.hub.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.hub._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["HubPlugin", "app"]


class HubPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
