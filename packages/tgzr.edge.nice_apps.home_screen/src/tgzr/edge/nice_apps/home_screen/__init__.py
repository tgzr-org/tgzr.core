"""Home screen app for tgzr.edge.nice_client: the client's launcher.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    home_screen = "tgzr.edge.nice_apps.home_screen:HomeScreenPlugin"

points at :class:`HomeScreenPlugin`. The app is in :mod:`.app`, its pages in
:mod:`.home_page` and :mod:`.preferences_page`, its layout rules in :mod:`.model`.
"""

from tgzr.edge.nice_apps.home_screen import (  # noqa: F401 - they register
    actions,
    attention,
    home_page,
    preferences_page,
    widgets,
)
from tgzr.edge.nice_apps.home_screen.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.home_screen._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["HomeScreenPlugin", "app"]


class HomeScreenPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
