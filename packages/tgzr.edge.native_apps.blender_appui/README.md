# tgzr.edge.native_apps.blender_appui

`AppUI` (`tgzr.libs.app_ui`, V3-D70) inside Blender started by Native Apps: talking to the
artist in Blender's own UI. Ported from DCC sessions' `BlenderUI` (`tgzr.dcc.blender`).

- **GUI:** `notify` shows a popup (and prints a line), `progress` drives the window manager's
  progress bar, `ask` registers an operator whose properties are the form's fields and shows
  it with `invoke_props_dialog`; `on_done` gets the validated model, or `None` when cancelled.
- **Background (`blender -b`):** `tgzr.libs.app_ui.HeadlessUI`: JSON lines, and `ask` answers
  at once from `values` or raises `InputRequired`.

Install it with the code using it: a package of yours that calls `AppUI` inside Blender
depends on `tgzr.edge.native_apps.blender_appui`, and Native Apps installs it with your
requirements (`native_apps.settings`). Its service package applies to the runtime `"app"`
only, so inside Blender `current.service(AppUI)` gives `BlenderUI` at `DEFAULT` priority (a
studio replaces it at `PROD`):

```python
from tgzr.libs.app_ui import AppUI
from tgzr.orgs.connect.script import current

ui = current.service(AppUI)  # TGZR_SERVICES=1 in the run's environment
```

Python 3.10 and up (Blender's own Python); `bpy` is imported only when a method runs.
