---
name: tgzr-dcc-plugin
description: Write a tgzr DCC plugin, a studio tool that runs inside a DCC (Blender 5.3 first; Maya, Houdini, Nuke later) in the environment of the entity being worked on, calling the org through module contracts. Use when creating or changing a Blender plugin for tgzr (BlenderPlugin, the tgzr.dcc.blender.plugins entry point, the TGZR menu, ctx.register_class, ctx.menu, ctx.session), enabling a plugin for some shots with environment specs, understanding how the agent launches a DCC (probe, provided packages, --target package folder, bootstrap), the one-context-per-process rule and the relaunch offer, testing a plugin inside Blender in background mode, making DCCs available with launchers (the `launchers` environment profile, tgzr.launchers entry points, DccLauncher, launch recipes), or adding a new DCC integration (launcher, integration package, plugin base class).
---

# Writing a DCC plugin for tgzr

A DCC brings its **own embedded Python** (Blender 5.3: Python 3.13, with numpy and a
few other packages bundled). tgzr runs studio plugins inside it, in the environment of
the entity being worked on (a shot, an asset...), without touching what the DCC ships.

Packages:

- `tgzr.dcc.core`: the contract (launchers, probe, bootstrap, `DccPlugin`,
  `DccContext`, one context per process). Ships this skill.
- `tgzr.dcc.blender`: the Blender integration (`BlenderLauncher`, the TGZR add-on,
  `BlenderPlugin`, `BlenderContext`) and a reference plugin, `tgzr.dcc.blender.example`.

## How a DCC session starts

**First, the org makes Blender available (V3-D60):** an admin adds `tgzr.dcc.blender`
to the **`launchers`** environment profile, usually at the org root (a show may pin
another version). Nothing is added by default, and the agent never uses launchers from
its own environment: without that spec, no DCC can be opened.

A DCC session starts from the deep link `tgzr://<org>/context/<id>?run=blender` (or
`tgzr run --profile dcc:blender`). The client's **Open in Blender** action of this
system was removed (V3-D61): the one users see now is Native Apps', a separate
system. The client asks the
local agent: `app.context.agent.run(entity, "dcc:blender", [file...], dcc="blender")`.
The agent then:

1. **builds the context's `launchers` environment** (a venv with the computer's Python,
   from the org's lock) and runs `python -m tgzr.dcc.core.probe` in it. The launchers of
   that environment (`tgzr.launchers` entry points, here `BlenderLauncher`):
   - **find Blender**: standard install folders per OS, Steam, the Windows Store, and the
     executables or folders listed in `TGZR_DCC_BLENDER_PATHS`;
   - **probe** each install once (`blender -b --factory-startup --python-expr ...`):
     Blender and Python versions, platform, and the distributions Blender bundles (the
     **provided** set), cached in `<home>/dcc/blender/` per executable and modification time;
   - write a **catalog** (JSON): the installs, their probes and their **launch recipes**.

   The agent reads only that catalog (cached in `<home>/launchers/`, per lock hash, while
   the executables keep their modification times; `tgzr launchers --org ... --context ...
   [--refresh]` shows it). Every command it runs comes from code the org resolved;
2. asks the org for `environments.context` with that target and provided set, and picks
   the **highest Blender in the spec's version range** (`interpreter`, for example
   `~=5.3.0`); none fits: "SH010 needs Blender ~=5.3.0; installed: 5.2.1, 5.4.0";
3. builds (once per lock hash) a **`--target` package folder** with Blender's own Python.
   Provided packages are constrained at their bundled versions and never installed;
4. fills the install's launch recipe: `blender [file] --python <env>/tgzr_bootstrap.py`, with the context variables
   (`TGZR_ORG`, `TGZR_CONTEXT`, `TGZR_LOCK_HASH`, `TGZR_AGENT_URL`,
   `TGZR_AGENT_SECRET`, `traceparent`), `TGZR_DCC_SITE` and the spec's `env`. Nothing
   goes on `PYTHONPATH`.

The bootstrap (standard library only) puts the package folder first on `sys.path`, stops
with a message when Blender's Python does not match the lock, imports `tgzr.dcc.blender`
(every `dcc:` environment has it: the `dcc` org module adds it), builds the context and
loads the plugins.

## A Blender plugin

A plugin is a `BlenderPlugin` subclass named by an entry point in the
`tgzr.dcc.blender.plugins` group:

```toml
[project]
name = "studio.blender.tools"
requires-python = ">=3.12"          # must include Blender 5.3's Python 3.13
dependencies = ["tgzr.dcc.blender", "tgzr.orgs.modules.tasks"]  # contracts only

[project.entry-points."tgzr.dcc.blender.plugins"]
studio_tools = "studio.blender.tools:StudioTools"
```

```python
from typing import Any

from tgzr.dcc.blender import BlenderContext, BlenderPlugin


class StudioTools(BlenderPlugin):
    name = "studio_tools"
    dcc_api = ">=1,<2"  # checked like client_api; ">=1.1,<2" for services, entries, settings

    def register(self, ctx: BlenderContext) -> None:
        import bpy  # only inside Blender

        class STUDIO_OT_publish(bpy.types.Operator):
            bl_idname = "studio.publish"
            bl_label = "Publish"

            def execute(self, context: Any) -> set[str]:
                self.report({"INFO"}, f"Publishing in {ctx.entity.label}")
                return {"FINISHED"}

        ctx.register_class(STUDIO_OT_publish)  # unregistered automatically
        ctx.menu("Publish", "studio.publish")  # an entry in the top-bar TGZR menu

    def unregister(self) -> None:
        pass  # only what register did beyond ctx helpers
```

- Import `bpy` inside `register` (or in a module only Blender imports): the agent and
  your tests import the plugin's package outside Blender too.
- `ctx.register_class(cls)` and `ctx.menu(label, operator)` are undone when the plugin
  unregisters; `ctx.add_cleanup(fn)` registers any other undo step.
- Use Blender's own UI (operators, panels, menus). **No Qt in Blender.**
- **Failures are contained:** a plugin that fails to import, asks for another `dcc_api`
  or raises in `register` is **refused** and listed with its reason in the TGZR menu;
  Blender and the other plugins keep running.

## The context

`register` receives a `BlenderContext` (a `DccContext`):

| Attribute | What |
|---|---|
| `ctx.session` | a `tgzr.orgs.connect.OrgSession` on the context's org; tokens come from the agent's broker |
| `ctx.entity` | `EntityRef(id, type, code, path, name)` from `tgzr.orgs.contract.builtins.entities`, the same class as NiceApps' (V3-D51); `ctx.entity.label` is the path ("PRJ / SQ01 / SH010"), or the id when the org could not be reached |
| `ctx.org`, `ctx.lock_hash`, `ctx.profile` | the org URL, the environment's lock hash, `dcc:blender` |
| `ctx.agent` | the local agent (relaunches) |
| `ctx.warnings` | sentences shown in the TGZR menu |
| `ctx.settings(ref)` | a module's settings key for the context's entity, folded down the tree by the org (V3-D49): `ctx.settings(acme.project).fps`; read when called |

Call the org only through **module contracts** (the module's base install, never its
`[org]` extra), and give commands a retry could send twice an idempotency key:

```python
from tgzr.dcc.blender import BlenderContext
from tgzr.orgs.connect import idempotency_key_for
from tgzr.orgs.modules.tasks import contract as tasks


def open_tasks(ctx: BlenderContext) -> list[tasks.TaskRow]:
    return ctx.session.query(tasks.board, {"parent_id": ctx.entity.id, "include_done": False})


def mark_done(ctx: BlenderContext, task_id: str) -> None:
    ctx.session.command(
        tasks.complete_task, {}, aggregate_id=task_id, idempotency_key=idempotency_key_for("complete", task_id)
    )
```

The reference plugin `tgzr.dcc.blender.example` lists the context's tasks, marks one
done and submits a render job (`jobs` module, when the org has it).

## Services (V3-D48)

Plugins offer and use typed services (`tgzr.libs.services`, the same mechanism as
NiceApps and scripts). Declare them as class attributes; they are read before any
`register`:

```python
from tgzr.dcc.core import Provide, ServicePriority


class SymphonyTools(BlenderPlugin):
    name = "symphony"
    provides = (Provide(NamingService, StudioNaming),)  # PROD unless told otherwise
    requires = (WorkFiles,)

    def register(self, ctx: BlenderContext) -> None:
        files = ctx.service(WorkFiles)
```

- Loading is three steps: import every plugin class, resolve, then register providers
  before consumers, whatever their entry point names.
- The highest priority wins: a studio's `PROD` plugin replaces the integration's
  `DEFAULT` (the integration module's `PROVIDES`) without forking anything. Two
  providers at the highest priority refuse the consumers, naming both.
- A plugin requiring a contract nothing provides is **refused** with the reason (in
  the TGZR menu); so are the plugins using what it provides.
- **Service packages** (`tgzr.edge.services` entry points, `ServicePackage`) in the
  entity's environment take part too: the same services work in the client and in
  `tgzr run --with-services` scripts. Their implementations get only `name` and a
  context with `session` and `entity`.
- An implementation is built once per process, with its provider (`self.provider`;
  for a plugin, `self.provider.context` is the `DccContext`).

### Work files and the artist's UI: `WorkFiles`, `DccUI` (V3-D53)

Every integration provides two services at `DEFAULT` priority (Blender: `PROVIDES` in
`tgzr.dcc.blender`), so a plugin never writes `bpy` (or `maya.cmds`...) code for them:

```python
from pydantic import BaseModel, Field
from tgzr.dcc.core.services import DccUI, InputRequired, WorkFiles


class ShotForm(BaseModel):  # bool, int, float (bounds: a range), str, Literal/Enum, Path
    frames: int = Field(ge=1, le=500, title="Frames", description="How many to render")
    quality: Literal["draft", "final"] = "draft"


class Tools(BlenderPlugin):
    name = "tools"
    requires = (WorkFiles, DccUI)

    def register(self, ctx):
        files, ui = ctx.service(WorkFiles), ctx.service(DccUI)
        decision = files.open(path)  # one context per process: "relaunch" for another lock hash
        files.save()  # stamps the context
        ui.notify("Scene built", "info")
        with ui.progress("Exporting", total=10) as p:
            p.update(3, "camera")
        ui.ask(ShotForm, title="Render", values={"frames": 24}, on_done=self.render)  # None: cancelled
```

- **`ask` takes a callback**: a Blender dialog cannot block Python code. Another field
  type is refused (`UnsupportedField`). Labels and hints come from the fields' `title`
  and `description`, as in `pydantic_ui`.
- **Background mode** never waits: `notify` and `progress` print one JSON line each
  (`TGZR_NOTIFY:`, `TGZR_PROGRESS:`); `ask` calls `on_done` at once with complete
  `values`, otherwise raises `InputRequired` naming the missing fields; `open` of another
  lock hash's file returns the decision and does not keep the file open.
- `WorkFiles` covers the current file only: naming, versions and storage paths are yours
  (a studio replaces `WorkFiles` at `PROD` to add them).
- Blender's `is_modified()` is only meaningful in the GUI (background Blender keeps no
  undo stack).
- In the `python` profile, `tgzr run --with-services` gives the printing `HeadlessUI` as
  `DccUI` (`tgzr.dcc.core`'s service package, for scripts only), so shared code runs there too.

## Batch work: entry points (V3-D52)

An **entry point** is a function the agent runs in a DCC of the entity's environment,
after the plugins load, with or without the DCC's window:

```python
# studio_tools/batch.py (in the dcc:blender environment)
import json


def build_scene(runtime) -> int:  # runtime: tgzr.dcc.core.runtime.DccRuntime
    files = runtime.ctx.service(WorkFiles)  # services work as in a plugin
    ...
    with open(runtime.result_path, "w") as f:  # TGZR_RUN_RESULT, read by whoever started the run
        json.dump({"built": True}, f)
    return 0  # the process's exit code (None is 0, an exception is 1)
```

```sh
tgzr run --org ORG --context SH010 --profile dcc:blender --background \
    --entry studio_tools.batch:build_scene -- sh010.blend
```

- `runtime` has `session`, `entity`, `lock_hash`, `ctx` (the `DccContext`), `plugins` and
  `result_path`. The same signature works in the `python` profile, with
  `tgzr.orgs.connect.script.current` as the argument.
- **Background** (`--background`, `blender -b`): the entry runs right after the plugins,
  then Blender ends with its code. Nothing ever prompts: a file of another environment
  prints its relaunch decision (`TGZR_OPEN_DECISION:`) and is not relaunched.
- **GUI:** the entry runs once Blender's window is up; the session stays open for the
  artist ("open, build, hand over").
- From a NiceApp: `app.context.agent.run(entity, "dcc:blender", [file], background=True,
  entry=...)`, then `app.context.agent.process(record["id"], wait=60)` for `exit_code`,
  `output` (the log file) and `result`.
- The reference: `tgzr.dcc.blender.example:batch_info`.
- An integration supports entries with `is_background()`, `schedule(fn)` (run once the GUI
  is ready) and `exit(runtime, code)`.

## Deploying a plugin to some shots

Plugins reach Blender through the entity's **`dcc:blender` environment spec**
(the `tgzr-environments` skill): add the package to the spec of the project, sequence or
shot that needs it; children inherit it. Set the Blender version range in the spec's
`interpreter` (`~=5.3.0`).

A plugin with `default_enabled = False` (like the example) loads only when the spec's
`env` names it in `TGZR_DCC_PLUGINS` (comma separated):

| Spec field | Value |
|---|---|
| requirements (add) | `tgzr.dcc.blender[example]` |
| env | `TGZR_DCC_PLUGINS=example` |

## One context per process

An embedded interpreter cannot unload what it imported, so **a Blender process runs in
exactly one lock hash**:

- on save, the add-on writes the scene property `tgzr_context` (org, entity id, lock hash);
- opening a file of the **same lock hash** does nothing, even for another entity;
- opening a file of **another lock hash** offers **Relaunch in SH020**: the agent starts a
  new Blender in that context with the file. *Open anyway* is allowed and shown as a
  warning in the TGZR menu. In background mode (`-b`) the decision is returned
  (`runtime.current().last_decision`) instead of shown;
- **Switch context...** in the TGZR menu does the same for another entity.

Do not keep state that assumes the context can change inside a process.

## Testing

- **Unit tests** run anywhere: give a `BlenderContext` a fake session
  (`ctx._session = FakeSession()`) and test the functions your operators call.
- **Inside Blender**, in background mode: build a package folder with Blender's
  interpreter (`uv pip install --target site --python <blender python> <your package>`),
  then run
  `blender -b --factory-startup --python-exit-code 1 --python <bootstrap.py> --python tests/run_in_blender.py`
  with `TGZR_DCC_SITE=site`, `TGZR_DCC_NAME=blender` and the context variables. The
  script reads `tgzr.dcc.core.runtime.current()` (plugins loaded and refused, menu
  entries), saves and opens files, and writes what it saw to a JSON file the pytest
  side asserts. tgzr.core's own `packages/tgzr.dcc.blender/tests/test_blender_real.py`
  does this with the real agent; mark such tests `blender` and skip them unless
  `TGZR_TEST_BLENDER` points at a Blender executable.
- Blender's Python is found by the probe:
  `blender -b --factory-startup --python-expr "import sys; print(sys.executable, sys.version)"`.

## Adding another DCC

One launcher, one integration package, one plugin base class and one check (like `tgzr.tools.devops ci blender`); nothing
changes in the org, the agent or the desktop executable:

- a `DccLauncher` subclass (`find_installs`, `probe_argv`, `launch_argv` honouring
  `background=`, optionally `launch_env` and `version_expr`) in the `tgzr.launchers`
  entry point group. The launcher probe turns `launch_argv` / `launch_env` into a
  `LaunchRecipe` (data: `{bootstrap}`, `{site}`, `{file}`, `{files}`); override
  `launch_recipe` for a command they cannot express, and set `has_background = False`
  for a DCC without a background mode. Orgs add the package to their `launchers`
  environment profile;
- a package `tgzr.dcc.<name>` whose module defines `CONTEXT_CLASS`, `PLUGIN_BASE` and
  `install(runtime)` / `refresh(runtime)` / `uninstall(runtime)` (the menu, the save and
  load hooks writing and checking the context), `is_background()` / `schedule(fn)` /
  `exit(runtime, code)` for entry points, and later `PROVIDES` with its `WorkFiles` and
  `DccUI` (V3-D53);
- startup hooks: Maya a module file on `MAYA_MODULE_PATH` with a `userSetup.py`,
  Houdini a package JSON on `HOUDINI_PATH`, Nuke `NUKE_PATH` with `init.py`; Qt UIs
  use the DCC's own PySide (a provided package).
