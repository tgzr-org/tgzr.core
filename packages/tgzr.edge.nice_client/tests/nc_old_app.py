"""A client API 2 plugin: refused by a client API 3 client (test_nc_apps)."""

from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

app = NiceApp("old", client_api=">=3.8,<4")


class OldPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
