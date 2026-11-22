## What it is for

Themes for NiceGUI apps:
- a theme has a **light and a dark palette** (Quasar brand colors, page, surface and text colors), **typography**
  and **shape** (corner radius, NiceGUI gap and padding, shadows);
- typography covers fonts, loaded from Google Fonts by name: the editor suggests `FONTS` (Inter, Nunito,
  Poppins, IBM Plex Sans, Black Ops One, Advent Pro) and any other name can be typed. It also covers
  **tracking** (letter spacing: tighter, tight, normal, wide, wider, widest) and size;
- **backgrounds** follow three roles (see below): **page**, **chrome** and **surface**;
- the **mode** (auto / light / dark, **dark** by default) is a separate setting, so switching theme keeps the
  mode and vice versa.

The app stores the **config**, a JSON-able dict, and restores it on init. Everything else is in
`tgzr.libs.nice.tools.themes`.

## Usage

```python
from nicegui import app, ui
from tgzr.libs.nice.tools.themes import ThemeEditor, ThemeManager, ThemeSwitcher

themes = ThemeManager(load_config(), on_change=save_config)  # config: None the first time


@ui.page("/")
def index():
    themes.apply()  # theme + mode on this page, kept up to date
    with ui.header():
        ThemeSwitcher(themes, on_edit=lambda: ui.navigate.to("/themes"))


@ui.page("/themes")
def edit_themes():
    themes.apply()
    ThemeEditor(themes)
```

- **One shared manager:** a manager created at app init is shared, so every open page follows its changes.
- **Per browser:** `ThemeManager.per_browser()`, called in a page function, keeps the config in
  `app.storage.user` (needs `storage_secret` in `ui.run`). That is server-side storage keyed by a browser
  cookie, kept in files on the server's disk by default. So it is **not suitable for horizontally scaled
  cloud apps** unless NiceGUI uses Redis (`NICEGUI_REDIS_URL`). `reset_invalid=True` starts from the defaults
  when the stored config is invalid, instead of raising. The demo uses it.
- **Restoring the config:** `ThemeManager(config)` and `manager.load(config)` raise `ThemeError` on an invalid or
  outdated config, such as an unknown theme name, and change nothing. The app decides what to do then, e.g.
  start from the defaults.

## Backgrounds: page, chrome, surface

| role | elements | colors (per palette) | pattern |
|---|---|---|---|
| **page** | behind everything | `page`, `page_text` (empty: `text`) | `backgrounds.page` |
| **chrome** | header, footer, drawer | `chrome`, `chrome_text` (empty: unchanged) | `backgrounds.chrome` |
| **surface** | cards, menus, dialogs, tables | `surface`, `text` | none, for readability; `surface_opacity` below 1 lets the page pattern show through, and `surface_blur` (px, 0: off) blurs it to keep the content readable |

- **Patterns:** a pattern layer has these settings:
  - `pattern`: none, a built-in name (`builtin_patterns()`: crosses, diagonal, diagonal_flow, dots, grid,
    matrix_rain, scanlines, snowfall, sparks, waves, waves_flow, zigzag; the `_flow` ones, `matrix_rain`,
    `snowfall` and `sparks` are animated), or an uploaded SVG;
  - `color`: a palette color, so it follows light and dark mode;
  - `opacity` and `scale`.
- **Drawing:** the SVG is used as a CSS mask on a `::before` layer filled with that color. Only its shapes
  count, not its colors.
- **Uploads:** an uploaded SVG (up to 50 kB, with width/height in px or a viewBox) is sanitized
  (`sanitize_svg`) and stored in the theme itself, so exported themes carry their patterns. Scripts, event
  attributes, animations, foreign content and outside references are removed. A stored config is sanitized
  again when loaded.

`surface_blur` uses CSS `backdrop-filter`. Like any filter, it makes a surface the containing block of its
`position: fixed` descendants: a fixed element inside a card is then placed relative to the card.

## Config

```json
{"version": 1, "theme": "Ocean", "mode": "dark", "themes": [ {custom theme}, ... ]}
```

Built-in themes (`BUILTIN_THEMES`: TGZR, Ocean, Forest, Ember, Graphite, Matrix, Winter, Hell, Default) are not
stored. The first one, TGZR, is the current theme of a new manager (it uses Lato, bundled with
`tgzr.libs.nice`, and loads nothing from Google Fonts); Default is plain Quasar. Without a config, or when the
config has no `mode`, the mode is `DEFAULT_MODE`: dark. To use your own built-in themes, pass `ThemeManager(builtins=[...])`.

## Manager

| | |
|---|---|
| `current`, `mode`, `themes`, `builtin_names`, `custom_names` | state |
| `select(name)`, `set_mode("auto" \| "light" \| "dark")` | choose |
| `save(theme, replace=None)` | add or update a custom theme (`replace`: the custom theme it replaces, to rename it) |
| `duplicate(name, new_name=None)`, `rename(name, new_name)`, `delete(name)` | built-in themes cannot be saved over or deleted; the default copy name is "<name> Copy" (`unique_name()` adds 2, 3… if taken) |
| `apply()` → `ThemeHandle` | per page; `handle.preview(theme)` shows another theme on this page only |
| `config`, `load(config)` | what the app stores and restores |

## Components

- **`ThemeSwitcher(manager, on_edit=None)`**: a header button with the themes, the mode and an optional
  "Edit themes…" entry.
- **`ThemeEditor(manager)`**: pick, use, duplicate, rename, delete, export and import themes, and edit them with a
  form. Duplicate and Rename ask for the name (Duplicate proposes "<theme> Copy"). Rename keeps unsaved changes.
  Its colors, sliders and nested sections come from `pydantic_ui`. Changes preview live on this page and
  apply when you Save.
- **`ThemePreview()`**: buttons in every brand color, inputs, a card, a table, a menu, a dialog and
  notifications.

`theme_css(theme)` gives the CSS of a theme, if you need it outside a NiceGUI page.

## How it applies

- `apply()` adds a hidden element that keeps one `<style>` in the page head, plus a `ui.dark_mode`.
- The CSS sets Quasar's color variables (`--q-primary`… and `--q-dark`, `--q-dark-page`) under `body.body--light`
  and `body.body--dark`, and NiceGUI's `--nicegui-default-gap` / `--nicegui-default-padding`.
- It also sets fonts, the base size and the corner radius of cards, buttons, fields, menus and tables.
- **Tracking** other than `normal` sets the letter spacing of everything except icons (spacing would break
  icon ligatures). `normal` keeps Quasar's own spacing for each text style.
- **Size** sets the body text and scales the root font size by `size / 14`. So headings and everything sized in
  `rem` keep their proportions, including NiceGUI's gap and padding. Quasar parts sized in `px` (e.g. field
  line height) don't change.
- Theme values are validated: colors are hex, font names are letters, digits, spaces, `_` and `-`. So a stored
  config cannot inject CSS.
