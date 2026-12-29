---
name: tgzr-nice-ui
description: Use tgzr.libs.nice, the tgzr NiceGUI elements and tools — pydantic_ui (forms, cards, tables and dialogs generated from pydantic models), remote_ui (UI documents built on a server and rendered by a client, used by org module pages), themes (ThemeManager, ThemeSwitcher, ThemeEditor), branding (get_branding, the installed look with its logo and favicon), Sortable (drag-and-drop lists), SchematicView (a node graph to pan and zoom, with wires between ports), FilePreview (a file, video or image with pan, zoom, annotations and download, inline or full window), FollowBottom (a scroll area that stays at its bottom, like a chat) and juice (festive effects such as fireworks, poppers, a wave through tiles, bursts and bounces). Use when building UI in a tgzr NiceApp or an org module page, or editing a form for a pydantic model in NiceGUI.
---

# tgzr.libs.nice: NiceGUI elements and tools

NiceGUI is **not** a dependency: the application brings it (NiceGUI ≥ 3.19;
the tgzr desktop client does). Importing `tgzr.libs.nice` alone does not
import NiceGUI; importing an element module does. Add it to a NiceApp's
runtime dependencies: `uv add tgzr.libs.nice`.

To see every element with a live demo and its help, install the demo extra
and run it: `uv run --with "tgzr.libs.nice[demo]" tgzr.libs.nice.demo`
(http://127.0.0.1:8081).

## pydantic_ui: UI generated from pydantic models

```python
from typing import Annotated

from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import (
    UI,
    PydanticCard,
    PydanticDialog,
    PydanticForm,
    PydanticTable,
    SliderField,
)


class Shot(BaseModel):
    code: Annotated[str, UI(label="Shot code")]
    frames: Annotated[int, SliderField.Options(step=10), Field(ge=1, le=500)] = 100


def save(shot: Shot) -> None: ...


PydanticForm(Shot, on_submit=save)  # save() gets a new, validated Shot
```

- A `FieldFactory` picks a `FieldUI` per field. Built-ins cover str, numbers,
  bool, Enum/Literal, dates, lists, nested models, lists of models, and JSON
  as a fallback.
- Options go in `Annotated`: `UI(...)` for any field, or a typed
  `<FieldUI>.Options(...)`, which also selects that FieldUI. Pydantic's
  `title`, `description`, bounds and `examples` are used too.
- A model built from a JSON Schema has no `Annotated`: the schema says it.
  `ColorField` (a color picker) matches a `str` whose `json_schema_extra`
  has `"format": "color"`; `tgzr.edge.nice_client.schema_model` keeps a
  property's `format`.
- Your own FieldUI: subclass it and register it in a copy of the factory,
  `FieldFactory.default().copy().register(MyField)`.
- Forms show each pydantic error on its field, nested fields included. A
  `list[Model]` is edited as a table with dialogs.

Prefer these over hand-written forms for any pydantic model: validation then
stays in one place, the model.

## remote_ui: UI as data

A backend builds a document with `RemoteUI`, which mimics `nicegui.ui` but
needs no NiceGUI, and `dump()`s it as JSON. A NiceGUI frontend renders it
with `RemoteRenderer`. This is how org modules ship pages to clients.

```python
from tgzr.libs.nice.tools.remote_ui import RemoteUI

ui = RemoteUI()
with ui.card():
    ui.input("Name").mark("name")
    ui.button("Save", on_click=ui.actions.post("/api/save", values=["name"], target="result"))
    ui.column().mark("result")
doc = ui.dump()
```

```python
from tgzr.libs.nice.tools.remote_ui import RemoteRenderer

RemoteRenderer(base_url="https://backend").render(doc)  # in a NiceGUI page
```

- Events carry **actions, never code**: `navigate`, `get`, `post`, `command`,
  `notify`, `set_value`, `open`, `close`, `reload`, `custom` (in `ui.actions`).
  `values` sends the values of the marked inputs (markers, or `{field: marker}`).
- A list of actions runs in order and stops at the first failure, which is
  shown as a negative notification "Action failed: ...".
- A `get`/`post`/`command` response is either a document, which replaces the
  children of the `target` container, or `{"actions": [...]}`, which is run;
  anything else is ignored. An error answered as `application/problem+json`
  fails the action with the problem's `detail`.

### Running org commands from a page

An org takes commands only as envelopes on `POST /commands` (the old
`/aggregates/...` routes are gone), so a module page changes the org with
`ui.actions.command`, never `post`:

```python
act = ui.actions
ui.input("Code").mark("new-code")
ui.button(
    "Create",
    on_click=[
        act.command("entities.Entity.create", values={"code": "new-code"}, payload={"type": "project"}),
        act.notify("Project created", type="positive"),
        act.reload(),  # a command answers a CommandResult: reload the page to show the change
    ],
)
ui.button("Archive", on_click=act.command("entities.Entity.archive", entity_id, expected_version=3))
```

The renderer POSTs `{"command", "aggregate_id", "expected_version", "payload"}`
to `<base_url>/commands` with the user's own headers (their token), where
`payload` is the static `payload` with the collected `values` merged over it.
The name must be `<ns>.<Aggregate>.<command>`; `aggregate_id` is `None` for a
creating command. In the document the action is
`{"action": "command", "command": "entities.Entity.archive", "aggregate_id": "e1", "expected_version": 3, "payload": {...}, "values": {"field": "marker"}, "target": "marker"}`
(fields left at `None` are omitted). `post` stays for non-org backends.
- The renderer validates each document before building it: only catalog
  elements and parameters, no `:prop` (JavaScript) props, no unsafe URLs, no
  `sanitize`. Requests go only to `base_url`'s origin and `allowed_origins`.
  `custom` actions run handlers the renderer was given (`actions={name: handler}`).
- `RemoteRenderer(confirm_actions=True)` asks the user before any action that
  reaches out (`navigate`, `get`, `post`, `command`, `custom`), naming what it
  does; actions that only change the page run as is. Use it for a document
  someone else wrote (a message's body, V3-D45).

## themes

```python
from nicegui import ui
from tgzr.libs.nice.tools.themes import ThemeManager, ThemeSwitcher

themes = ThemeManager(None, on_change=lambda config: None)  # restore your saved JSON config; save it on change


@ui.page("/")
def page() -> None:
    themes.apply()  # theme + light/dark mode on this page, kept up to date
    with ui.header():
        ThemeSwitcher(themes)
```

`ThemeManager.per_browser()` keeps the config in NiceGUI's per-browser
storage. `ThemeEditor` and `ThemePreview` edit and show themes.

- A new manager shows the first built-in theme, **TGZR**, in **dark** mode
  (`DEFAULT_MODE`); the user picks another theme or mode (auto / light /
  dark) with the `ThemeSwitcher`. Other built-ins: Ocean, Forest, Ember,
  Graphite, Matrix, Winter, Hell and Default (plain Quasar).
- `ThemeManager(config)` raises `ThemeError` on an invalid or outdated
  config (e.g. it names a theme that no longer exists): catch it and start
  again from `ThemeManager(on_change=...)`.
- The theme's **chrome** (the header, footer and drawers: the palette's
  `chrome` and `chrome_text` colors, and the chrome pattern) is CSS, and it
  also styles any element with one of two classes (give the element a
  position, e.g. `relative` or `absolute`, so the pattern stays inside it).
  They differ only when the palette has no chrome color (most built-in
  themes), where the header and the drawers differ too:
  - `tgzr-chrome`: styled **like the header**; without a chrome color, the
    primary color with white text.
  - `tgzr-drawer`: styled **like a drawer**; without a chrome color, Quasar's
    drawer (white, or the dark surface `--q-dark`). Use it for a side pane
    or panel inside a page:

    ```python no-check
    ui.column().classes("tgzr-drawer relative w-80 h-full overflow-y-auto p-3")
    ```

  Rounded corners that follow the theme's radius: the class `rounded-borders`.
- A theme sets Quasar's brand colors for both modes. Style with them
  (`color="primary"`, `bg-primary`, `text-negative`, `bg-info`...) and not
  with fixed colors (`color=white`, `bg-orange-100`), which are unreadable
  in one mode or the other.
- In a NiceApp the client owns the page layout and applies the user's theme
  on every page: apply themes only in standalone apps, never in a plugin's
  pages.

## branding

```python
from nicegui import ui
from tgzr.libs.nice.branding import get_branding

branding = get_branding()  # once per process, before ui.run(): static routes, CSS links
ui.run(root, favicon=branding.favicon())  # None: NiceGUI's favicon


def root() -> None:
    branding.apply()  # on every page: content padding, logo hover
    themes.apply()  # colors, fonts, light/dark mode: the theme's (see themes)
    branding.side_logo()
```

`get_branding()` (D67) returns the installed branding with the highest
`branding_weight` (a class attribute: the others are never built), or
`TGZRBranding` when none is installed. When several share the highest
weight, the first by entry point name is used and a warning names them all
(V3-D44); an entry point that fails to load, or is not a
`Branding` subclass, is logged and skipped. `Branding.get()` gives one
instance per branding class. The TGZR client calls `get_branding()`; the
launcher keeps `TGZRBranding`.

A branding package subclasses `Branding` and declares it as an entry point:

```toml
[project.entry-points."tgzr.libs.nice.branding"]
acme = "acme_branding:AcmeBranding"
```

```python
from pathlib import Path
from nicegui import ui
from tgzr.libs.nice.branding import Branding

HERE = Path(__file__).parent


class AcmeBranding(Branding):
    branding_weight = 10  # beats a lower one installed alongside
    name = "acme"  # its files are served at /branding/acme/
    static_folder = HERE / "static"

    def favicon(self) -> Path:  # the page favicon and the desktop window icon
        return HERE / "static" / "favicon.png"

    def _install(self) -> None:  # once per process: shared head HTML
        ui.add_head_html(f'<link rel="stylesheet" href="{self.static_url("acme.css")}">', shared=True)

    def logo(self, classes="w-12"):
        ui.image(self.static_url("logo.svg")).classes(classes)
```

Override the logo methods the application uses (`logo`, `side_logo`,
`front_logo`, ...): the base ones draw placeholders. Process-wide setup
goes in `_install()`, per-page setup in `apply()`. A branding never deals
with fonts: colors, fonts and dark mode come from the theme, which also
loads the fonts it names (D68: Lato and Advent Pro are bundled in
`tgzr.libs.nice` and always loaded locally; other families come from Google
Fonts when the theme's `google_fonts` is on). Call a branding in standalone
apps (the launcher), not in a plugin's pages: the client applies its own.

`default_theme = "Acme"` (class attribute, V3-D41) names the theme users
start with until they pick another: a built-in theme or one an installed
package declares (see "Themes from packages"). None: TGZR.

## Themes from packages

A package adds themes to the TGZR client (V3-D41) in the entry point group
`tgzr.libs.nice.themes`: a `Theme`, a list of them, or a callable returning
either. Make the theme on Manage → Themes, export it as JSON, ship the file
next to the module:

```toml
[project.entry-points."tgzr.libs.nice.themes"]
acme = "acme_look:THEMES"
```

```python
from pathlib import Path
from tgzr.libs.nice.tools.themes import load_theme

THEMES = [load_theme(Path(__file__).parent / "acme_theme.json")]
```

The client offers them next to the built-in themes, read-only (a user
duplicates one to change it), after a restart; the hub lists such packages
as "Look and feel". Names are unique: the built-ins, then the packages by
distribution and entry point name; a taken name is skipped and logged.
`installed_themes()` gives the installed packages' themes,
`available_themes()` the built-ins and them; a standalone app offers them
with `ThemeManager(config, builtins=available_themes(), lenient=True)`.

`ThemeManager(..., default_theme=, lenient=)`: `default_theme` is the theme a
new config starts on (and the fallback); `lenient=True` loads a config saved
when other themes were installed without losing the user's own themes: a
current theme no longer there becomes the default, a user's theme whose name
a package now uses is kept as "<name> (mine)"; `manager.notices` says what
was repaired. A config invalid in itself still raises `ThemeError`.

## Mentions

```python no-check
from tgzr.libs.nice.controls.mentions import MentionInput, MentionPicker, Suggestion, mentions, render_mentions


async def suggest(trigger, text, group):  # trigger: "people" or "entities"
    return [Suggestion("member", "member:42", "Zoe", icon="person")]


body = MentionInput(suggest, label="Message")
to = MentionPicker(suggest, kinds={"member", "group"}, label="To")
render_mentions(body.text, on_click=lambda id: print(id))
```

`Suggestion(..., dot="#43a047", dot_text="Online")` puts a colored dot before the name in
`MentionInput`'s list (a member's presence).

A mention is stored as a token: `@[Zoe](member:<id>)`, `@[layout](group:layout)`,
`#[PX / T1](entity:<id>)` (`token(suggestion)`, `mentions(text)` ->
`(kind, id, label)`, `to_display(text)` -> `@Zoe`). In `MentionInput`, `@`
suggests people and groups, `@<group>:` that group's members, `#` entities
(`triggers="@"` for people only); the area shows `@Zoe`, `.text` gives the
tokens. `MentionPicker` is a chip field (`.picked`: the suggestions; `clearable=True`: a clear button).
`render_mentions` shows sanitized markdown (someone else may have written it)
with each mention a chip. In a TGZR client, `tgzr.edge.nice_client.mentions.
org_suggest(session)` gives a ready `suggest`.

## PathCrumbs

A path to walk: each section goes up to it, each `/` lists the children of
the section before it (asked each time it opens): the next section's siblings,
or, for the last `/`, what is below the path.

```python no-check
from tgzr.libs.nice.controls.path_crumbs import Crumb, PathCrumbs


async def children(crumb: Crumb) -> list[Crumb]:
    return [Crumb("sh020", "SH020", detail="Shot 20")]  # the list shows detail, then label


PathCrumbs([Crumb("px", "PX", enabled=False), Crumb("sh010", "SH010")], children=children, on_pick=go)
```

`on_pick` gets the `Crumb` (sync or async). The last section is where the path
is (a label); `enabled=False` shows a section that is not picked and whose `/`
is disabled. Markers: `<marker>-crumb-<i>`, `<marker>-under-<i>` (the `/` after
section `i`), `<marker>-child-<label>`,
`<marker>-no-child` (`marker="path"`). In a TGZR client,
`tgzr.edge.nice_client.entity_path.EntityPath` walks the org's entities.

## ColorSelect and color_dot

Choices that each have a color (statuses): a select whose options show a dot of
their color, and the dot alone. A color is what NiceGUI's `color=` takes (a
Quasar name `green-7`, a Tailwind one, CSS); None: no dot.

```python
from tgzr.libs.nice.controls.color_choice import ColorSelect, color_dot

color_dot("green-7")
ColorSelect({"": ("None", None), "done": ("Done", "green")}, value="done", label="Status")
```

`ColorSelect` is a `ui.select` (`.value`, `.options`, `on_change`); the field
shows the chosen option's dot.

## InlineEdit and show_pending

A value edited in place, written to the org: clicked, it becomes a select of
its choices (a `ColorSelect`, opened at once) or a text input when there are
none. Choosing, or Enter, saves; Escape, or leaving the input, cancels. While
`save` runs, the value asked for shows dimmed with a spinner and takes no
click; `save` returns False when refused (after telling the user why), and the
old value comes back.

```python
from tgzr.libs.nice.controls.inline_edit import InlineEdit, show_pending


async def save(code: str) -> bool:
    ...  # the command, then read it back (min_position); False: refused, told
    return True


InlineEdit("todo", choices={"todo": ("To do", "grey")}, save=save, marker="eb-status")
undo = show_pending(cell)  # the same waiting look for a value edited elsewhere (a dialog)
```

`choices=None`: any text. `fresh_choices=` (async) reads them again when an
edit starts. `marker` prefixes the parts' markers: `-edit` (the control,
clicked), `-text`, `-color`, `-select`, `-input`, `-pending`. In tests, wait
for `-pending` to go before reading `-text`: it shows the value asked for
while the write runs.

## resize_handle

```python
from nicegui import ui
from tgzr.libs.nice.layout.resize_handle import resize_handle

with ui.element("div").classes("relative h-full").style("width: 240px") as panel:
    resize_handle(lambda w: panel.style(f"width: {w}px"), min_width=160, max_width=480)
```

A thin strip on an edge of its parent (`edge="right"`, the default, or
`edge="left"` for something anchored on the right): dragging it changes the
width in the browser at once, and on release `on_resize(width)` gets the final
width, clamped to `min_width`..`max_width`. The parent must be positioned
(`relative`...). `target=".q-drawer"` resizes the closest ancestor matching a
CSS selector instead (the client's drawers set their `width` prop with it; the
Entity Browser resizes its columns).

## FilePreview and show_file_preview

```python
from tgzr.libs.nice.controls.file_preview import FilePreview, show_file_preview

FilePreview(url, name="plan.png", content_type="image/png").classes("w-full h-96")  # an element
show_file_preview(url, name="plan.png", content_type="image/png")  # full window
```

A toolbar (name; in the middle a checkered background toggle that shows an
image's transparent parts, and the annotate toggle when annotations are on; zoom out / reset / zoom in, download, and close when
it can close) over the file. Images pan with a drag and zoom with the wheel. A pixel
image is never enlarged to fit: it starts at its own size, or smaller when it
does not fit. An SVG (`image/svg+xml`) starts fitted. A video (`video/...`) plays with the
browser's controls (no zoom, no annotations), at its own size or smaller to fit; when the browser has
no codec for it, a card says so. The desktop (Qt WebEngine) plays WebM (VP8, VP9) and AV1, **not
H.264**: convert such files first. Serve video files with `app.add_media_file`. Other types show a card.
`show_file_preview` is a full-window dialog that Escape, the close button or a
click beside the image or video closes. `src` is a URL the page loads or a `data:` URL.
Download goes through `ui.download` (`download_src`; a `data:` URL is sent as
bytes) unless you pass `on_download`; the desktop asks where to save it.

With `on_save_annotated(data, content_type, name)`, images can be annotated
(pen, highlighter, eraser, colors, undo, clear) and **Save annotated** hands you the
image with its strokes at full size (`download_bytes` downloads it; a JPEG or
WebP stays so, the rest becomes PNG, named `<name>-annotated.<ext>`). It comes
through a hidden `ui.upload`: the live connection refuses messages over 1 MB.
`max_annotated_bytes` and `on_too_large(size)` guard the size. The preview
stays open with its strokes until you close the dialog `show_file_preview`
returns. A callback runs in the preview's slot: open your own dialogs inside a
container of yours (`with my_container, ui.dialog():`).

## FollowBottom: keep a scroll area at its bottom

```python
from nicegui import ui
from tgzr.libs.nice.layout.follow_bottom import FollowBottom

with ui.scroll_area():
    rows()  # a refreshable: FollowBottom stays after it
    follow = FollowBottom()
```

Like a chat: the area starts at the bottom and stays there while its content
grows or it resizes (new rows, images that load late, an area that was
hidden), until the reader scrolls up: then it stays where they are, also when
the rows are drawn again. `follow.stick()` goes back to the bottom
and follows again; call `follow.release()` before scrolling to something else
yourself. Prefer it to `scroll_area.scroll_to(percent=1)` right after a
refresh, which runs before the new content is laid out.

## Sortable

```python
from nicegui import ui
from tgzr.libs.nice.data.sortable import Sortable

with Sortable(on_change=lambda e: print(e.old_index, e.new_index), group="shots"):
    for name in ("sh010", "sh020", "sh030"):
        ui.label(name)
```

Each direct child can be dragged to another position, or into another
`Sortable` with the same `group`. The item is moved on the server side first,
then `on_change` runs (on a move between two containers, the source and then
the target are notified). On a touch screen, `touch_delay=0.15` asks for a short
hold before a drag, so a swipe over the items scrolls and a longer hold opens
their context menu. For a grid, style it `display: grid` with
`align_items="stretch"`.

## SchematicView: a node graph

```python
from nicegui import ui
from tgzr.libs.nice.data.schematic_view import Port, SchematicView

with ui.element("div").classes("w-full").style("height: 20rem"):  # it fills its parent
    view = SchematicView(fit=True)
with view.viewport, ui.row().classes("gap-16"):
    for name in ("model", "rig"):
        with ui.card():
            Port(f"{name}.in")
            ui.label(name)
            Port(f"{name}.out", color="positive")
view.add_wire("model.out", "rig.in")
with view.hud("top-right"):  # stays in its corner
    ui.button(icon="fit_screen", on_click=lambda: view.zoom_to_fit())
```

You lay the nodes out in `view.viewport` with rows and columns (the view does not place them). A wire
joins two port ids, before or after the ports exist, and follows them by itself; it is not drawn while one
is hidden. Panning and zooming (wheel, pinch, `zoom_in()`, `zoom_to_fit()`) stay in the browser;
`on_zoom` tells the percent. `Port(open=True)`, `port.toggle_open()` show a port whose content is unfolded;
`Port(on_click=...)` makes it clickable. Put a scrolling list or text to select in a `NoPanElem()`: there, a drag
does not pan and the wheel scrolls. `grid=True` shows dots. Colors are the theme's (`"primary"`) or CSS.

To let the user edit the graph, give each node `.props("data-node")` and pass `on_connect=` (a drag from a port makes
a wire; `e.from_port`, `e.to_port`, `None` when dropped on the background, `e.x`, `e.y`; you call `add_wire`),
`can_connect=lambda a, b: ...` (the other ports are dimmed) and `on_wire_click=` (`e.wire`). `view.start_connect(port_id)`
starts a wire from a menu: it follows the pointer until a click, or Escape.

## person_avatar: someone's face

```python
from tgzr.libs.nice.controls.person_avatar import person_avatar

person_avatar(member_id, "Ada")  # the initial, on a color of their own
person_avatar(member_id, "Ada", picture=url, size=24)
```

The color comes from the key: give the same key everywhere (the member id) and a person has the same
color in every app.

## juice: festive effects

For a moment worth celebrating (a first sign-in, a finished checklist), not for
every click. `juice()` is the page's one `Juice`: a canvas over the whole window
(above dialogs, under notifications) that never takes a click, plus springs on
the page's own elements. With reduced motion (the system's, unless
`Juice.reduced` is set) every effect is a short glow.

```python
from tgzr.libs.nice.tools.juice import juice

juice().fireworks()  # 1 to 5 rockets
juice().poppers()  # ribbons from the bottom corners
juice().squash(clock)  # the wind-up, just before another effect
juice().wave(clock, "[data-tile]")  # targets: a CSS selector or elements
juice().bounce(box)  # squash and stretch (a checkbox)
juice().hop(row, 0.6)  # jump and shine (a row, a card)
juice().burst(box, "sparks")  # or "stars", "popper"
juice().burst(box, "stars", 2.0, ["#ff00ff", "#00ffff"])  # larger, in these colors only
```

Effects are sent to the browser (`run_method`): in NiceGUI's user simulation,
patch `Juice.run_method` to see which ones a page played.
