# tgzr.libs.native_apps

Native Apps without UI (V3-D61): the contract of **native app plugins** and the runtime that
runs a native app (Blender, Krita...) in an entity's context. The Native Apps app
([tgzr.edge.nice_apps.native_apps](../tgzr.edge.nice_apps.native_apps)) is its UI; scripts and farm nodes use it
as is (no NiceGUI here).

## A plugin

A `NativeApp` subclass, named by an entry point in the group `tgzr.native_apps`:

```toml
[project.entry-points."tgzr.native_apps"]
krita = "studio_krita:Krita"
```

```python
from tgzr.libs.native_apps import NativeApp


class Krita(NativeApp):
    name = "krita"
    title = "Krita"
    extensions = (".kra",)
```

That is a complete plugin: Native Apps runs the executable configured on the computer with the
files and the environment variables of the entity's settings. A plugin may also:

| | |
|---|---|
| `versions` | the versions it supports, each with its Python version (`{"5.3": "3.13"}`; `None`: no Python). The settings choose one; the highest is the default |
| `finds_installs`, `find_installs()` | find installs on the computer, so it runs unconfigured (a farm node) |
| `executable_of(path)` | accept an install folder as the configured path |
| `runtime_requirements(version)` | the packages it needs inside the app |
| `launch(request)` | the command and environment variable operations starting the app |
| `runs_entries` | its startup code calls the run's entry (`TGZR_NATIVE_APP_ENTRY`, `package.module:function`) after starting; without it, a run with an entry is refused |

## Running

```python
from tgzr.libs.native_apps import NativeApps

apps = NativeApps(org_url, home / "orgs" / slug / "apps" / "native_apps", session=session, runner=agent_client)
apps.run("blender", shot_id, ["/proj/sh010.blend"])  # the agent's run record
apps.open("/proj/sh010.blend", shot_id)  # the app for the extension
apps.run("blender", shot_id, ["/proj/sh010.blend"], background=True, entry="studio.batch:build")  # batch work
apps.open("/proj/sh010.blend", shot_id, env={"STUDIO_REQUEST": "..."})  # variables for this run only (not TGZR_*)
```

One way to decide each thing:

- **the entity**: the caller gives it;
- **the version**: the entity's settings (`native_apps.settings`, from the org module
  [tgzr.orgs.modules.native_apps](../tgzr.orgs.modules.native_apps)), else the plugin's default;
- **the executable**: this computer's configuration, `orgs/<org>/apps/native_apps/config.json`
  (`executables` per version, or `executable` for an app without versions); a plugin that finds
  installs runs unconfigured with the install of that version;
- **the packages and variables**: the plugin's runtime requirements, then the settings'
  operations. The client resolves them with the org's publisher policy indexes and installs them
  with `--target` in `envs/<key>/site` (key: requirements, Python, platform, indexes), reused
  until they change or the environment is updated; `manifest.json` keeps the requirements, where
  each came from, the resolved packages and who used it;
- **the editable packages**: this computer's configuration (`config.json`, `editable` per app,
  `ConfigFile.add_editable`): project folders installed editable (`-e`) in every environment of
  the app built here, replacing a required package of the same name; part of the environment's
  key, so never shared with runs without them;
- **the app opening a file**: the only plugin handling its extension; with several, the
  settings' `extensions`, else `AmbiguousApp` (the UI asks the user).

Failures are `NativeAppError`s saying what to install or configure: "cannot run Blender 5.2:
not configured; set its executable in Native Apps > Blender".

The run is started by the agent (`POST /spawn`): output captured, a process secret for the
org's tokens, `TGZR_ORG`, `TGZR_CONTEXT`, `TGZR_NATIVE_APP`, `TGZR_NATIVE_APP_VERSION`,
`TGZR_NATIVE_APP_SITE` (the environment folder) and `TGZR_NATIVE_APP_EDITABLE` (`name=folder`
entries, `os.pathsep`-separated) in its environment; its label names the editable packages.

Code inside the app reads these variables and reaches the org with
`tgzr.orgs.connect.script.current` (Python 3.10 and up). A plugin's startup script, if it has
one, ships in the plugin's package: the plugin passes the installed file to the app (Blender:
`--python`), puts `TGZR_NATIVE_APP_SITE` first on `sys.path` and calls `site.addsitedir` on it
(the `.pth` files of editable packages).
