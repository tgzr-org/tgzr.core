# tgzr.libs.plugins

Plugins discovered through one entry-point group (V3-D50). It depends on `packaging` only, so it
also runs inside a native app's embedded Python without bringing uv, httpx, pydantic or tomlkit.

- `Plugin`, `PluginManager`: a host declares a plugin type and a manager for one entry-point group.
  An entry point may give a plugin instance, a plugin class, a list of these, or a callable
  returning one. Each loaded plugin carries its `PluginOrigin` (group, entry point, distribution,
  version).
- A plugin that fails to import, resolve or pass `PluginManager.validate` (or reuses a name)
  becomes a `BrokenPlugin` with a reason and never stops the others, unless the manager is
  `strict`.
- `PluginManagerRegistry.report()` lists every manager of the process as plain data.
- `distributions_providing(group)` lists the installed distributions of a group.

```python
from tgzr.libs.plugins import Plugin, PluginManager


class Exporter(Plugin):
    def export(self, path): ...


class ExporterManager(PluginManager[Exporter]):
    EP_GROUP = "acme.exporters"


exporters = ExporterManager().get_plugins()
```

`tgzr.libs.package_management.plugin_manager` re-exports the same objects (one registry whichever
import path is used).
