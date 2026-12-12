---
name: tgzr-native-apps
description: Write a native app plugin for tgzr Native Apps (V3-D61), which runs an app such as Blender or Krita in an entity's context from the TGZR desktop, or use Native Apps from another app or a script. Use when creating a NativeApp plugin (the tgzr.native_apps entry point, versions with their Python, find_installs, executable_of, runtime_requirements, launch), its "Open in <App>" action (actions_for), configuring native apps per entity (the native_apps.settings key, cascading RequirementOps and EnvVarOps), running or opening a file with NativeAppsService or tgzr.libs.native_apps.NativeApps, batch work (entry=, runs_entries), understanding the environments Native Apps builds (requirements, manifest, update), testing a package inside an app without releasing it (editable packages), code inside the app reaching the org (script.current, the TGZR_NATIVE_APP_* variables, the "app" service runtime), talking to the artist inside the app (AppUI from tgzr.libs.app_ui, Blender's in tgzr.edge.native_apps.blender_ui), Blender startup hooks (tgzr.native_apps.blender.startup), or the agent's generic runs (POST /spawn, terminate, output) and the Processes app.
---

# Native apps for tgzr

**Native Apps** runs native apps (Blender, Krita, any program) in the context of an entity
(a project, a shot, a task) from the TGZR desktop. It is a prototype (V3-D61) beside the DCC
system (`tgzr-dcc-plugin`); the two share nothing.

| Package | Role |
|---|---|
| `tgzr.libs.native_apps` | the plugin contract and the runtime, no UI (scripts and farm nodes use it); ships this skill |
| `tgzr.edge.nice_apps.native_apps` | the Native Apps app: pages, `NativeAppsService`, `actions_for` |
| `tgzr.orgs.modules.native_apps` | the org module: the settings key `native_apps.settings`, and the app for every member |
| `tgzr.edge.native_apps.blender` | the Blender plugin, its "Open in Blender" action and its startup script |
| `tgzr.edge.native_apps.blender_example` | tools inside Blender, to copy: a startup hook adding a Hello TGZR menu and side panel tab |
| `tgzr.edge.nice_apps.processes` | the Processes app: the org's runs, their output, Kill |

## One way to decide each thing

| What | Decided by |
|---|---|
| the entity | the caller (always given) |
| the version | the entity's settings (`apps.<name>.version`), else the plugin's default (the highest it supports) |
| the executable | the computer's configuration in Native Apps (`orgs/<org>/apps/native_apps/config.json`: `executables` per version, or `executable` for an app without versions); unconfigured, a plugin that finds installs uses the install of that version |
| Python packages | the plugin's `runtime_requirements`, then the settings' requirement operations |
| editable packages | this computer's configuration (Native Apps > <app>): project folders installed editable in every run of the app here |
| environment variables | Native Apps' own (`TGZR_NATIVE_APP`, `TGZR_NATIVE_APP_VERSION`, `TGZR_NATIVE_APP_SITE`, `TGZR_NATIVE_APP_EDITABLE`), the plugin's `launch`, the settings' `env`, then the app's `env` |
| the app for a file | the only installed plugin with its extension; with several, the settings' `extensions`, else a dialog (UI) or `AmbiguousApp` (headless) |

A run that cannot start raises a `NativeAppError` saying what to install or configure:
"cannot run Blender 5.2: not configured; set its executable in Native Apps > Blender".
Packages are never checked against what the app bundles: a package states the app versions
it supports.

## A plugin

```toml
[project]
name = "studio.krita.native"
dependencies = ["tgzr.libs.native_apps", "tgzr.edge.nice_apps.native_apps"]

[project.entry-points."tgzr.native_apps"]
krita = "studio_krita:Krita"

[project.entry-points."tgzr.edge.actions"]     # "Open in Krita" on every entity
native_app_krita = "studio_krita.actions:package"
```

```python
# studio_krita/__init__.py: no UI import (the farm and scripts load it)
from pathlib import Path

from tgzr.libs.native_apps import Install, LaunchRequest, LaunchSpec, NativeApp
from tgzr.orgs.contract.cascading import EnvVarOps


class Krita(NativeApp):
    name = "krita"  # its key in settings and configuration
    title = "Krita"
    extensions = (".kra",)
    versions = {"5.2": "3.10"}  # version -> the Python it bundles (None: no Python); optional
    finds_installs = True  # optional: find_installs is implemented
    runs_entries = False  # optional: True when its startup code calls TGZR_NATIVE_APP_ENTRY

    def find_installs(self) -> list[Install]:
        exe = Path("/usr/bin/krita")
        return [Install("5.2", exe)] if exe.is_file() else []

    def runtime_requirements(self, version: str | None) -> list[str]:
        return []  # packages the plugin itself needs inside the app

    def launch(self, request: LaunchRequest) -> LaunchSpec:
        # request: version, executable, files, background, site (the --target folder or None), entry
        return LaunchSpec(
            argv=[str(request.executable), *request.files], env=EnvVarOps.of(("set", "KRITA_NO_SPLASH", "1"))
        )
```

```python
# studio_krita/actions.py: imported by the client only
from tgzr.edge.nice_apps.native_apps.actions import actions_for

from . import Krita

package = actions_for(Krita)
```

- A basic plugin sets only `name`, `title` (and `extensions`): Native Apps runs the
  configured executable with the files.
- A startup script ships **in the plugin's package** and is passed as the installed file
  (`Path(__file__).with_name("startup.py")`), only when `request.site` is set (an
  environment). It runs on the app's Python: standard library only, the oldest Python the
  plugin supports, a main guard (never imported). It puts `site` first on `sys.path`, then
  calls `site.addsitedir` on it so editable packages' `.pth` files are processed.
- `executable_of(path)` turns a configured folder into the executable (Blender accepts its
  install folder).
- A plugin that fails to load is listed with its reason on the Native apps page.

## Settings

The org module declares `native_apps.settings` (`NativeAppsSettings`); set it on the org or
any entity (admin UI, the client's settings editor, or a command):

```python
from tgzr.orgs.contract.builtins.settings import SetSettings, set_settings

session.command(
    set_settings,
    SetSettings(
        entity_id=project_id,
        key="native_apps.settings",
        values={
            "apps": {
                "blender": {"version": "5.3", "requirements": [{"op": "add", "requirement": "studio-blender-tools>=2"}]}
            },
            "env": [{"op": "prepend_path", "name": "OCIO_PATHS", "value": "/studio/ocio"}],
            "extensions": {".exr": "krita"},
        },
    ),
)
```

`RequirementOps` (`add`, `remove`, `version`) and `EnvVarOps` (`set`, `delete`,
`prepend_path`, `append_path`, `ensure_in_path`) are **cascading** types
(`tgzr.orgs.contract.cascading`): a shot's operations add to its project's instead of
replacing them; `apps` and `extensions` are `CascadingMap`s (entry by entry). Plain fields
(`version`) replace the inherited value. `settings.app("blender").requirements.apply()` gives
the requirements.

## Environments

When the requirements (or the editable packages) are not empty (the app must have Python for its version), the client
resolves them with uv against the org's publisher policy indexes (V3-D26) and installs them
with `--target` in `orgs/<org>/apps/native_apps/envs/<key>/site`. The key is the requirements,
the Python version, the platform and the indexes: the environment is shared by every entity
asking for the same, and kept until the requirements change or someone presses **Update**
(resolved again). `manifest.json` keeps the requirements, the operation and level each came
from, the installed packages and who used it; the Environments page shows them. No lock is
ever stored in the settings: a package wanting exact versions pins them itself.

## Testing a package inside an app: editable packages

In **Native Apps > <app>**, open **Advanced** and add the project folder (a `pyproject.toml`
naming the package) under "Editable packages (this computer only)", or `apps.config.add_editable("blender", folder)`.
Every run of that app built on this computer installs it editable (`uv pip install --target
... -e <folder>`, its dependencies resolved from the org's indexes); a package the settings
require with the same name is replaced. Edit the code, restart the app: no rebuild, no Update.
A change in `pyproject.toml` (dependencies) builds another environment by itself.

- It is configuration of this computer, never org data, and never shared with runs without it
  (the environment key includes the folders).
- It is always visible: a badge on the app, the run's notification ("... with editable
  packages: studio-tools (this computer only)"), its label in Processes, the Environments page,
  `TGZR_NATIVE_APP_EDITABLE` (`name=folder` entries) and a line printed at startup.
- Paths added by `.pth` files come after the app's own packages: an editable package named like
  one the app bundles loses to it.
- Farm nodes do not get them yet (the farm runner is not built).

## Code inside the app

Read the run's variables (`TGZR_ORG`, `TGZR_CONTEXT`, `TGZR_NATIVE_APP`,
`TGZR_NATIVE_APP_VERSION`, `TGZR_NATIVE_APP_SITE`, `TGZR_NATIVE_APP_EDITABLE`,
`TGZR_NATIVE_APP_ENTRY`, `TGZR_RUN_RESULT`); reach the org
with the script context, which uses the agent's process secret for the org's tokens:

```python
from tgzr.orgs.connect.script import current
from tgzr.orgs.modules.tasks import contract as tasks

entity = current.entity  # TGZR_CONTEXT; None outside a run started by the agent
rows = current.session.query(tasks.board, {"parent_id": entity.id, "include_done": False})
```

`tgzr.orgs.contract`, `tgzr.orgs.connect` and `tgzr.libs.services` support Python 3.10 and up;
a module contract used inside an app must support the app's Python too.

**Services inside an app** (`TGZR_SERVICES=1`): `current.service(...)` loads the service
packages for the runtime **`"app"`** (V3-D70), not `"script"`: a service package meant for
native apps declares `runtimes=("script", "app")` (storage, entity collections) or no
`runtimes` (naming). **Talking to the artist** is `AppUI` (`tgzr.libs.app_ui`), the same in
every app: `notify`, `progress`, and `ask(form, *, title, values=None, on_done)` with a pydantic
form (`bool`, `int`, `float`, `str`, `Literal`/`Enum`, `Path`) and a callback (`None`:
cancelled). Inside Blender, `tgzr.edge.native_apps.blender_ui` provides it (popups, the
progress bar, a dialog per `ask`); in background mode, and in scripts, it prints JSON lines
and `ask` answers at once from `values` or raises `InputRequired`. A package using `AppUI` in
Blender depends on `tgzr.edge.native_apps.blender_ui`:

```python
from tgzr.libs.app_ui import AppUI

ui = current.service(AppUI)
ui.ask(Publish, title="Publish", values={"frames": 100}, on_done=lambda answer: answer and publish(answer))
```

## Running from another app or a script

```python
from tgzr.edge.nice_apps.native_apps.services import NativeAppsService

native = app.require(NativeAppsService)
await native.get().run("blender", app.context.entity, ["/proj/sh010.blend"])
await native.get().open("/proj/sh010.blend", app.context.entity)  # None: the user cancelled the dialog
```

Without the client: `NativeApps(org_url, folder, session=session, runner=agent_client)` from
`tgzr.libs.native_apps` (`plan()` decides without starting; `run()`, `open()`).

### Variables for one run: `env=`

`run(..., env={"NAME": "value"})` (and `open`) sets variables for this run only, after the
settings' operations (the caller wins); `TGZR_*` names are refused. Use it for a request the
app's code reads at startup:

```python
await native.get().open(path, entity, env={"STUDIO_REQUEST": json.dumps(request)})
```

### Batch work: an entry

`run(..., entry="package.module:function")` (and `open`) calls a function of the run's
environment once the app started, after the startup hooks, without arguments:

```python
# studio_tools/batch.py, a package in the app's requirements
import json, os


def build_scene() -> int:
    import bpy

    ...
    with open(os.environ["TGZR_RUN_RESULT"], "w") as f:  # read by whoever started the run
        json.dump({"objects": len(bpy.data.objects)}, f)
    return 0  # the exit code: None or True is 0, False 1; an exception is 1 (printed)
```

```python
record = await native.get().run(
    "blender", entity, ["/proj/sh010.blend"], background=True, entry="studio_tools.batch:build_scene"
)
done = await run.io_bound(app.context.agent.process, record["id"], wait=60)  # exit_code, result (a path)
```

- **Background:** the entry runs at once (on the opened file), then the app exits with its code.
- **With a window:** it runs once the window is up; the app stays open ("open, build, hand over").
- Only plugins with `runs_entries` (Blender) run entries; the others refuse. The entry's package
  must be in the app's requirements (or an editable package): an empty environment is refused.
- The run's record and the Processes app show the entry and what it wrote to its result file.
- Not V3-D52's `tgzr run --entry` (DCC sessions): no `runtime` argument; read `script.current`.

## The agent runs them

Native Apps decides everything; the agent only runs (`POST /spawn` with `org`, `entity_id`,
`argv`, `env_ops`, `label`, `entry`, recorded only): output captured in `<home>/agent/runs/<id>/output.log`, a process
secret for the org's tokens (`TGZR_AGENT_URL`, `TGZR_AGENT_SECRET`), `TGZR_ORG`,
`TGZR_CONTEXT`, `TGZR_RUN_RESULT` (`<run>/result.json`), the process in its own group. `GET /processes?org=&history=1` lists an org's
runs, `GET /processes/{id}/output?from=` reads the output by offset,
`POST /processes/{id}/terminate` ends a run with the processes it started. The Processes app
shows them; an org client only acts on its own org's runs.

## Blender

`tgzr.edge.native_apps.blender`: versions 4.2, 4.5 (Python 3.11) and 5.3 (3.13); installs
found in the standard places, the version read from the `X.Y` folder next to the executable.
With an environment, it starts `blender [file] --python <plugin>/startup.py` (background:
`-b [file] --python-exit-code 1 --python ...`); without one, Blender as is. The script puts the
environment first on `sys.path`, processes its `.pth` files, calls each startup hook the
environment's packages declare, then the run's entry (`TGZR_NATIVE_APP_ENTRY`) if it has one:

```toml
[project.entry-points."tgzr.native_apps.blender.startup"]
studio_tools = "studio_blender_tools:register"   # called without arguments, inside Blender
```


## Testing

- `NativeApps(..., session=fake, runner=fake, plugins=[MyApp()], indexes=[], find_links=[wheels])`
  decides and builds against a local wheel folder; `plan()` returns the command without
  starting anything.
- In a client test, `tgzr.edge.nice_apps.native_apps.core.install(app.context, native_apps)` uses
  your instance; `run_action(manager, "native_app_<name>.open_<name>", context=..., item=entity)`
  runs the action.
- A real Blender: `TGZR_TEST_BLENDER=<blender> uv run pytest -m blender packages/tgzr.edge.native_apps.blender`.
- Without Blender, a hook's package can be checked like Blender loads it: `uv pip install
  --target site --python-version 3.13 <project>`, then `python -I <plugin>/startup.py` with
  `TGZR_NATIVE_APP_SITE=site` (no `bpy`, so only code that does not import it).
