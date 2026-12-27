"""App drawer for tgzr.edge.nice_client: every app and widget, and the user's favorites.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    apps_drawer = "tgzr.edge.nice_apps.apps_drawer:AppsDrawerPlugin"

points at :class:`AppsDrawerPlugin`. The app, its user document and its actions are in
:mod:`.app`, what it draws (the right drawer's tab, the App Drawer widget) in :mod:`.views`.
"""

from tgzr.edge.nice_apps.apps_drawer import views  # noqa: F401 - it registers
from tgzr.edge.nice_apps.apps_drawer.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.apps_drawer._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["AppsDrawerPlugin", "app"]


class AppsDrawerPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
