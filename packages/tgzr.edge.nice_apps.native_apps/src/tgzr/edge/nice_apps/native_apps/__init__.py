"""Native Apps for tgzr.edge.nice_client (V3-D61): run native apps such as Blender in an entity's
context, through native app plugins (``tgzr.libs.native_apps``) members install.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    native_apps = "tgzr.edge.nice_apps.native_apps:NativeAppsPlugin"

- :mod:`.app`: the pages and the service implementation;
- :mod:`.services`: ``NativeAppsService``, the contract other apps require;
- :mod:`.actions`: ``actions_for(plugin)``, the "Open in <App>" action of a plugin.

The org module ``tgzr.orgs.modules.native_apps`` declares the settings and gives this app to
every member.
"""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

from .app import app

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["NativeAppsPlugin", "app"]


class NativeAppsPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
