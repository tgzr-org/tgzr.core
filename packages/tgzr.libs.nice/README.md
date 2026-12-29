# tgzr.libs.nice

Custom [NiceGUI](https://nicegui.io) elements, components and tools, in four sub-packages:
`tgzr.libs.nice.controls`, `tgzr.libs.nice.data`, `tgzr.libs.nice.layout` and `tgzr.libs.nice.tools`.

NiceGUI is **not** a dependency: the application that uses these elements brings it (NiceGUI ≥ 3.19).
Importing `tgzr.libs.nice` alone does not import NiceGUI; importing an element module does.

## Elements

| element | |
|---|---|
| `tgzr.libs.nice.data.sortable.Sortable` | flex container whose children can be reordered by drag and drop (SortableJS 1.15.7, vendored, MIT) |
| `tgzr.libs.nice.data.schematic_view.SchematicView` | surface to pan and zoom (mouse, pen, touch), with wires between the `Port`s of its content, which the user can make: node graphs |
| `tgzr.libs.nice.controls.pydantic_ui` | `PydanticCard`, `PydanticForm`, `PydanticTable`, `PydanticDialog` generated from pydantic models (see below) |

### pydantic_ui

```python
from typing import Annotated
from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import UI, PydanticForm, SliderField


class Shot(BaseModel):
    code: Annotated[str, UI(label="Shot code")]
    frames: Annotated[int, SliderField.Options(step=10), Field(ge=1, le=500)] = 100


PydanticForm(Shot, on_submit=save)  # save(shot) gets a validated Shot
```

- A `FieldFactory` picks a `FieldUI` per field. Built-ins cover str, numbers, bool, Enum/Literal, dates,
  lists, nested models, lists of models, and JSON as a fallback.
- `Annotated` options: `UI(...)` for every field, and `<FieldUI>.Options(...)`, which is typed and also
  selects that FieldUI. Pydantic's `title`, `description`, bounds and `examples` are used too.
- Add your own FieldUI by subclassing it and registering it in a copy of the factory:
  `FieldFactory.default().copy().register(MyField)`.
- Forms return a new validated model and show each pydantic error on its field, nested fields included.
  A `list[Model]` is edited as a table with dialogs.

## Branding

`tgzr.libs.nice.branding` (D67): the look of an application (logo, favicon; never fonts, which are the theme's, D68). An application
calls `get_branding()`, which returns the installed branding with the highest `branding_weight`, or
`TGZRBranding` when none is installed. A branding package subclasses `Branding` and declares it in the
entry point group `tgzr.libs.nice.branding`; its `static_folder` is served at `/branding/<name>/`
(`static_url(rel)`), and `favicon()` gives the page favicon and the native window icon. A tie at the
highest weight: the first by entry point name is used, with a warning (V3-D44); an entry point that fails to load is logged and skipped.
See the `tgzr-nice-ui` skill.

## Tools

| tool | |
|---|---|
| `tgzr.libs.nice.tools.remote_ui` | a backend builds a UI with `RemoteUI` (no NiceGUI needed; it mimics `nicegui.ui` with completion) and `dump()`s it as JSON; a NiceGUI frontend renders it with `RemoteRenderer`. Events carry actions (navigate, get, post, notify, set_value, open/close, reload, custom), never code. |
| `tgzr.libs.nice.tools.stop_notice` | (D66) pages that stop reconnecting once their local server stops: `stop_notice_head(give_up_after=)` is a head script (it gives up after that many seconds without a connection, with **Try again**; `None`: never), and `NoticeServer(config, stop_message=)` is a `uvicorn.Server` that tells every open page before closing their connections (`None`: it does not, for a `--reload` child) |
| `tgzr.libs.nice.tools.themes` | themes with light and dark palettes, typography and shape: `ThemeManager` (the app stores its JSON-able `config` and restores it on init; `apply()` in each page), `ThemeSwitcher`, `ThemeEditor`, `ThemePreview`; the classes `tgzr-chrome` and `tgzr-drawer` give any element the theme's chrome, looking like the header or like a drawer when the palette has no chrome color; a theme loads the fonts it names (D68: Lato and Advent Pro are bundled and always loaded locally, others come from Google Fonts with `google_fonts`) |

`remote_ui` in short:

```python
# backend
from tgzr.libs.nice.tools.remote_ui import RemoteUI

ui = RemoteUI()
with ui.card():
    ui.input("Name").mark("name")
    ui.button("Save", on_click=ui.actions.post("/api/save", values=["name"], target="result"))
    ui.column().mark("result")
doc = ui.dump()

# frontend
from tgzr.libs.nice.tools.remote_ui import RemoteRenderer

RemoteRenderer(base_url="https://backend").render(doc)
```

A `get`/`post` response is either a document, which replaces the children of the `target`
container (an error if there is no target or it is unknown), or `{"actions": [...]}`, which is run.
The renderer validates each document before building it. It allows only catalog elements and
parameters. It rejects `:prop` (JavaScript) props, unsafe URLs and `sanitize`. Requests can only go
to allowed origins. The full help is on the demo page.

## Demo

From the development workspace (it installs `tgzr.libs.nice[demo]`):

```bash
uv run tgzr.libs.nice.demo            # http://127.0.0.1:8081 (--port, --host, --no-show)
```

The left drawer lists every element of the package, grouped by module path. It finds them
automatically: every `nicegui.element.Element` subclass in the four sub-packages. Tools are also
listed: modules that have a demo but no element. Click one to see its live demo and its developer
help.

To add a demo and help for an element in `tgzr.libs.nice.<group>.<module>`, mirror its public module path
under `src/tgzr/libs/nice/demo/`:

- `src/tgzr/libs/nice/demo/<group>/<module>.py` with a `demo()` function (sync or async) that builds the demo UI;
- `src/tgzr/libs/nice/demo/<group>/<module>.md` with the help, in Markdown.

An element without them still appears in the drawer, with its docstring as help.

## Installation

```bash
uv add tgzr.libs.nice             # the elements; your app brings NiceGUI
uv add "tgzr.libs.nice[demo]"     # + NiceGUI and the tgzr.libs.nice.demo app
```

## Development

This package lives in `packages/` of the `tgzr.core` monorepo, a uv workspace.
From the repository root:

```bash
uv sync --all-packages                    # every package editable in the root .venv
uv run pytest packages/tgzr.libs.nice     # NiceGUI user simulation, no browser
```

Every platform package is released in lockstep from one repository tag
(`vX.Y.Z`); siblings are named without a version in `pyproject.toml` and the
release pins them (the `tgzr-packaging-release` skill).

Custom components: give the Vue file a name that is unique across NiceGUI. NiceGUI imports each
component under its file stem, so for example our `tgzr_sortable.js` must not be named `sortable.js`,
which NiceGUI already uses.

## Versioning

The version comes from the `tgzr.core` repository's latest git tag (`vX.Y.Z`)
through [hatch-vcs](https://github.com/ofek/hatch-vcs). It is written to
`src/tgzr/libs/nice/_version.py` at build or install time, and that file is not
committed. This package is not tagged or released on its own: one tag releases
every platform package with `tools/release.py` (the `tgzr-packaging-release` skill).

Between tags, builds get a development version (`X.Y.Z+1.devN+g<hash>`).
