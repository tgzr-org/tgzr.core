# tgzr.edge.nice_apps.example

An example **NiceApp plugin** for `tgzr.edge.nice_client`:
a small notes app that uses every kind of handler a `NiceApp` offers. Copy it
to start your own app.

## What it shows

| Declaration | Where | What it does |
|---|---|---|
| `NiceApp("example", title=..., description=..., icon=..., client_api=">=2.4,<3", layout=ShellLayout(...))` | `app.py` | the app; its name is in its URLs and widget ids; `layout` opens the right drawer when the app is first shown |
| `@app.setup` | `open_store` | at load, before the client is ready: opens the notes file in the org's `apps/example/` folder |
| `@app.startup` (async) | `remember_ready` | once, when the client is ready |
| `@app.connect` | `count_connection` | each time a window or tab connects |
| `@app.page("/", title=...)` (async) | `main_page` | the main page, `/apps/example`; a slow call goes through `run.io_bound` |
| `@app.page("/notes", title=...)` | `notes_page` | `/apps/example/notes`: add and remove notes (a `ui.refreshable`) |
| `@app.page("/notes/{index}")` | `note_page` | a path parameter; not in the drawer (it has parameters) |
| `@app.page("/widgets", title=...)` | `widgets_page` | renders every widget of every installed app, and shows `WidgetNotFound` |
| `@app.page("/preferences", title=...)` | `preferences_page` | the app's preferences in a `PydanticForm`, with **Revert to default**; one of them shows or hides the note counter in the header (on by default), at once: the header item binds its visibility to `state.header_counter` |
| `settings = app.document("preferences", Settings)` | `app.py` | a **user document**: a pydantic model kept for the user in `apps/example/documents/preferences.json` and synced by the org to their other machines. `settings.load()` (the defaults until saved), `.save(value)`, `.delete()` (Revert to default), `.exists()`, and `@settings.on_change` when another machine changed it |
| `@app.header` | `note_counter` | a note counter in the header on every page, whichever app is shown (it gets the shown app and the page path), highlighted on the example's own pages, kept current by a binding |
| `@app.header_menu` | `menu` | "New note" (a dialog) and "About" in the header's ⋮ menu |
| `@app.right_panel` | `latest_panel` | its tab in the right drawer: the latest notes, a "New note" button (the header menu's dialog), and the count as a badge on the tab (the handler gets its `ui.tab`) |
| `@app.widget("clock", title=..., icon=..., size=(2, 1))`, `("note_count", ...)`, `("latest_notes", ..., options=LatestNotesOptions)` | | for any app, with metadata a home screen uses to list, size and configure them: `app.render_widget("widget:example:latest_notes", limit=5)` (validated by `LatestNotesOptions`); the clock fits its text to the space it is given (a CSS size container and `cqw`/`cqh` font units) |

Handlers read the client through `app.context`: `home` (the `HomeManager`),
`org_url`, `session`, `nicegui_app`, `manager` (every loaded app) and `shell`
(`shell.set_launcher_app(name)` makes an app the client's `/`; this example
does not call it).

## Packaging

```toml
# No dependency on tgzr.edge.nice_client or nicegui: the client venv provides them.
dependencies = []

[project.entry-points."tgzr.edge.nice_client.plugins"]
example = "tgzr.edge.nice_apps.example:ExamplePlugin"
```

`ExamplePlugin` (in `__init__.py`) is an `AppPlugin` whose `get_app()`
returns the app. The client refuses it, with a reason on Manage's Plugins page
(`/apps/manage/plugins`), if this client's API (`2.1`) is outside the app's
`client_api`.

An org installs the plugin in its members' clients by declaring it in a
module's `edge_requirements` (D48). For development, give it to the launcher
with `--editable`: with the rest of the `tgzr.core` packages if you work in
the monorepo, or on top of the released client if it is your own app (see
the `tgzr-nice-app` skill).

## Tests

From the root of the `tgzr.core` monorepo, after `uv sync --all-packages`:

```bash
uv run pytest packages/tgzr.edge.nice_apps.example
```

They load the app through the client's plugin loader and drive its pages with
NiceGUI's user simulation, under a test page standing in for the client's
shell. These tests are skipped until `tgzr.edge.nice_client` is ported to `tgzr.core`
(milestone M5): `tests/conftest.py` skips them when it is not installed.
