"""Entity Browser: the org's entities in columns (client API 3).

* ``/apps/entity_browser``: Browse (:mod:`.browse_page`);
* ``/apps/entity_browser/preferences``: the display options (:mod:`.preferences_page`).
"""

from tgzr.edge.nice_apps.entity_browser import browse_page, preferences_page  # noqa: F401 - they register
from tgzr.edge.nice_apps.entity_browser.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin


class EntityBrowserPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
