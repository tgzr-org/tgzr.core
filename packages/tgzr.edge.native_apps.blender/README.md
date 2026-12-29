# tgzr.edge.native_apps.blender

**Blender for Native Apps** (V3-D61): the native app plugin
([tgzr.libs.native_apps](../tgzr.libs.native_apps)) that runs Blender in an entity's context,
and its **Open in Blender** action.

- **Versions:** 4.2 and 4.5 (Python 3.11), 5.3 (Python 3.13). The entity's settings choose one
  (`native_apps.settings`, `apps.blender.version`); the highest is the default.
- **Where Blender is:** found in the standard places (`C:\Program Files\Blender Foundation`,
  Steam, `/Applications`, `/snap/blender/current`, `/opt/blender*`, `~/blender*`), the version
  read from the `X.Y` folder next to the executable. A Blender anywhere else (a portable one) is
  set in Native Apps, per version: its executable or its folder.
- **Packages:** the settings' requirements and this computer's editable packages are installed
  for the version's Python. With an environment, Blender starts with
  `--python <this package>/startup.py` (the installed file; never imported): the environment
  goes first on `sys.path`, its `.pth` files are processed (editable packages), then each
  startup hook the environment's packages declare runs:

  ```toml
  [project.entry-points."tgzr.native_apps.blender.startup"]
  studio_tools = "studio_blender_tools:register"
  ```

  Without packages, Blender starts as is. Code inside Blender reaches the org with
  `tgzr.orgs.connect.script.current`.
- **Services:** with an environment, `TGZR_SERVICES=1` is set, so `current.service(...)` gives
  the services of the environment's packages (`StorageService`, `NamingService`, `AppUI`...). An
  entity's settings may turn it off (`apps.blender.env`: `TGZR_SERVICES` set to `0`).
- **`startup.py`** runs on Blender's Python: standard library only, Python 3.10 at most (ruff's
  target for the file, and a test running it on 3.10).
- **Background runs** add `-b` and `--python-exit-code 1`.
- **An entry** (`NativeApps.run(..., entry="package.module:function")`, V3-D61): `startup.py`
  calls it after the hooks, without arguments (`TGZR_NATIVE_APP_ENTRY`). In the background,
  Blender then exits with its code (None or True: 0, False: 1, an int, an exception: 1); with a
  window, it runs once the window is up and Blender stays open. It may write its result to
  `TGZR_RUN_RESULT`. Checked with Blender 5.3 in the background.
