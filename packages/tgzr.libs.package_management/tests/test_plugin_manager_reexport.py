"""tgzr.libs.package_management.plugin_manager re-exports tgzr.libs.plugins (V3-D50)."""

from __future__ import annotations

import tgzr.libs.package_management as pm
import tgzr.libs.plugins as plugins
from tgzr.libs.package_management import plugin_manager


def test_every_name_is_the_same_object():
    assert plugin_manager.__all__ == plugins.__all__
    for name in plugins.__all__:
        assert getattr(plugin_manager, name) is getattr(plugins, name), name
        assert getattr(pm, name) is getattr(plugins, name), name


def test_one_registry_whichever_import_path():
    class Managed(plugin_manager.PluginManager[plugin_manager.Plugin]):
        EP_GROUP = "tests.reexport"

    manager = Managed([])
    assert manager in plugins.PluginManagerRegistry.get_plugin_managers()
