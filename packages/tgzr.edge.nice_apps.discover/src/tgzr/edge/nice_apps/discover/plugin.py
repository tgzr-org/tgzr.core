"""The entry point the client loads (``tgzr.edge.nice_client.plugins``)."""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

from .app import app


class DiscoverPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
