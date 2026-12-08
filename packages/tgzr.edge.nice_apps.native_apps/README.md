# tgzr.edge.nice_apps.native_apps

**Native Apps** (V3-D61), an app of [tgzr.edge.nice_client](../tgzr.edge.nice_client): run
native apps such as Blender in an entity's context, through **native app plugins** members
install from the hub ([tgzr.libs.native_apps](../tgzr.libs.native_apps) has the contract;
[tgzr.edge.native_apps.blender](../tgzr.edge.native_apps.blender) is the Blender one). The org
module [tgzr.orgs.modules.native_apps](../tgzr.orgs.modules.native_apps) declares the settings
and gives this app to every member.

| | |
|---|---|
| Native apps (`/`) | each installed plugin: its versions and Python, where the app is on this computer and, under **Advanced**, its **editable packages** (both saved in `orgs/<org>/apps/native_apps/config.json`), the installs it finds, what the context's settings ask for, Run |
| Environments (`/environments`) | each Python environment built for the apps: its requirements and where each came from (the plugin, an entity level, this computer), its editable packages, the installed packages, who used it (entity paths; code, type and id in a tooltip); Update (resolve again), Remove |
| `NativeAppsService` | other apps run an app (`run(app, entity, files, background=, entry=, env=)`: `entry`, a function of the run's environment called once the app started; `env`, variables for this run only, set over the settings', never `TGZR_*`) or open a file with its app (`open(path, entity)`: a dialog when several apps can and the settings choose none) |
| `actions_for(plugin)` | a plugin's "Open in <App>" action on any entity (its action package) |
| `native_apps.environment_user` | an action context (item `EntityRef`): the menu of each entity that used an environment, shown as an entity dropdown (a button with the type's icon and the path, the actions in its menu, "No actions" when none applies; not readable: the warning color and a menu item saying it cannot be found); the Entity Browser adds Show in Entity Browser there |

```python
from tgzr.edge.nice_apps.native_apps.services import NativeAppsService

native = app.require(NativeAppsService)
await native.get().open("/proj/sh010.blend", app.context.entity)
```

**Editable packages** are how a developer tests a package inside an app without releasing it:
project folders on this computer, installed editable in every run of the app built here (code
edits are used at the next start). They never reach the org, and are always shown: a badge on
the app, the run's notification ("... with editable packages: studio-tools (this computer
only)"), its label in Processes, the Environments page.

Runs are started by the agent (`POST /spawn`): the process manager app
([tgzr.edge.nice_apps.processes](../tgzr.edge.nice_apps.processes)) shows them.
