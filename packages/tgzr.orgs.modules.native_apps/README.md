# tgzr.orgs.modules.native_apps

A first-party [tgzr.orgs.org](../tgzr.orgs.org) module: the org side of **Native Apps**
(V3-D61), which runs native apps such as Blender from the desktop through plugins members
install. Its desktop app, [tgzr.edge.nice_apps.native_apps](../tgzr.edge.nice_apps.native_apps), goes to every
member through `edge_requirements`.

It declares one settings key, `native_apps.settings` (V3-D49), set on the org or any entity:

| Field | |
|---|---|
| `apps` | per app name (its plugin's name): `version`, `requirements` (Python packages), `env` (environment variables) |
| `env` | environment variables of every app |
| `extensions` | per file extension (`.exr`), the app opening it when several installed apps can |

`requirements` and `env` are **operations** that cascade down the entity tree
(`tgzr.orgs.contract.cascading`): a shot's `add` adds to its project's requirements,
`remove` and `version` change what was inherited. Other fields replace the inherited value.

```python
from tgzr.orgs.modules.native_apps import contract

settings = session.settings(contract.settings, shot_id)
blender = settings.app("blender")
blender.version, blender.requirements.apply(), blender.env.apply()
```

The org installs `tgzr.orgs.modules.native_apps[org]`.
