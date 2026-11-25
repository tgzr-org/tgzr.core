"""Basic Entity Browser: the org's entities in columns (client API 3).

* ``/apps/basic_entity_browser``: Browse (:mod:`.browse_page`);
* ``/apps/basic_entity_browser/settings``: the display options (:mod:`.settings_page`).
"""

from tgzr.edge.nice_apps.basic_entity_browser import browse_page, settings_page  # noqa: F401 - they register
from tgzr.edge.nice_apps.basic_entity_browser.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin


class BasicEntityBrowserPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
