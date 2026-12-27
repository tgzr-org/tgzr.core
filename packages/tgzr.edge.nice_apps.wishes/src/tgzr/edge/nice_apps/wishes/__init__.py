"""Wishes for tgzr.edge.nice_client (V3-D89): the org's wishlist, upvoted with trust.

:mod:`.app` holds the app, its state and the calls to the org; :mod:`.dialogs` what asks
something; :mod:`.pages` the list, a wish, and the widget.
"""

from tgzr.edge.nice_apps.wishes import pages  # noqa: F401 - it registers
from tgzr.edge.nice_apps.wishes.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.wishes._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["WishesPlugin", "app"]


class WishesPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
