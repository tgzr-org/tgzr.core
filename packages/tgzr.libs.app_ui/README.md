# tgzr.libs.app_ui

The UI of code inside native apps (V3-D70): talking to the artist in the app's own UI, the
same way in every app, in the background and in scripts. Ported from DCC sessions' `DccUI`
(V3-D53), without its `DccContext`. Python 3.10 and up, no UI toolkit: it runs on the apps' own
Python.

- **`AppUI`** (a `tgzr.libs.services` contract):
  - `notify(message, level="info")`;
  - `progress(title, total=None)`: a context manager giving a `Progress` (`update(done, message)`);
  - `ask(form, *, title, values=None, on_done)`: shows `form` (a pydantic model) prefilled with
    `values`; `on_done` gets the validated model, or `None` when cancelled. A callback, not a
    return value: an app's dialog may not block Python code (Blender's does not).
- **The form subset** (`form_fields`): `bool`, `int`, `float` (bounds as a range), `str`,
  `Literal` or `Enum` of strings (a choice), `Path`. Labels and hints: the fields' `title` and
  `description`. Another type raises `UnsupportedField`.
- **`HeadlessUI`**: one JSON line per notification (`TGZR_NOTIFY:`) and progress step
  (`TGZR_PROGRESS:`); `ask` calls `on_done` at once when `values` are complete, otherwise raises
  `InputRequired` naming the missing fields. It never waits.

Who provides it:

| Where | Implementation | Service runtime |
|---|---|---|
| `tgzr run --with-services` scripts | `HeadlessUI` (this package's `HEADLESS_UI`) | `script` |
| inside Blender started by Native Apps | `BlenderUI` (`tgzr.edge.native_apps.blender_appui`); `HeadlessUI` in background mode | `app` |

```python
from pydantic import BaseModel, Field
from tgzr.libs.app_ui import AppUI
from tgzr.orgs.connect.script import current


class Publish(BaseModel):
    comment: str = Field(title="Comment")
    frames: int = Field(default=100, ge=1)


ui = current.service(AppUI)  # TGZR_SERVICES=1
ui.ask(Publish, title="Publish", on_done=lambda answer: answer and ui.notify("published"))
```
