"""Example app plugin for tgzr.edge.nice_client: settings inherited down the entity tree.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    entity_settings_example = "tgzr.edge.nice_apps.entity_settings_example:EntitySettingsExamplePlugin"

The app needs its org module, ``tgzr.orgs.modules.entity_settings_example``, on the org: it
declares the settings key the app shows. The app itself is in :mod:`.app`.
"""

from tgzr.edge.nice_apps.entity_settings_example.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.entity_settings_example._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["EntitySettingsExamplePlugin", "app"]


class EntitySettingsExamplePlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
