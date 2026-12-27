"""Boost & Trust for tgzr.edge.nice_client (V3-D89): a person's points, wherever their org keeps them.

:mod:`.app` holds the app, what it knows of the wallet and the daily claim; :mod:`.service` the
:class:`~.service.PointsService` other apps charge points with; :mod:`.views` the page and the
widget; :mod:`.dialogs` boosting and paying; :mod:`.actions` what other apps' places offer.
"""

from tgzr.edge.nice_apps.points import actions, service, views  # noqa: F401 - they register
from tgzr.edge.nice_apps.points.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.points._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["PointsPlugin", "app"]


class PointsPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
