"""Settings (client API 3.5, V3-D74): the settings inherited down the entity tree.

* ``/apps/settings_editor``: a tab per key, the entity tree, the key at the selected level
  (:mod:`.page`);
* ``settings_editor.key_toolbar``, ``settings_editor.compare_toolbar``: action contexts
  (item ``SettingsKeyAt``), and the Edit settings action (:mod:`.app`).
"""

from tgzr.edge.nice_apps.settings_editor import page  # noqa: F401 - it registers
from tgzr.edge.nice_apps.settings_editor.app import app
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin


class SettingsEditorPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
