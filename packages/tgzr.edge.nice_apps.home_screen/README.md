# tgzr.edge.nice_apps.home_screen

A home screen for [tgzr.edge.nice_client](https://github.com/tgzr-org/tgzr.edge.nice_client):
the app makes itself the client's **launcher** (its `/`), in place of the builtin
`apps` list.

- **Full page**: the client's header is hidden when the home is first shown (its
  toggle icon shows it) and the left drawer has no toggle.
- **Attention** in the header, on every page: a bell with what needs the user's attention in
  this org (`org.attention`); its menu lists each app's part, and a part opens its app. Read
  when a window connects, when the menu opens, and every 20 seconds.
- **Dock**: one row of widgets at the top, the same on every screen.
- **Screens**: grids of widgets (8 columns x 5 rows by default), one shown at a
  time. Each screen has a title and a color. Switch screens with the dots under the
  dock (a capsule marks the current one), by swiping left or right (touch, pen or
  mouse), or with the arrow keys. The home fits the window: it never scrolls.
- **Widgets**: any app's `@app.widget`, plus the home's own:
  - **App shortcut** (`widget:home_screen:app`): opens an app;
  - **Clock** (`widget:home_screen:clock`, 2x1): the time with its seconds and the
    date (both options, on by default). Until every step of **Getting started** is
    ticked, it shows "Welcome, <name>! Start here →" instead (see Welcome below);
  - **Welcome** (`widget:home_screen:welcome`): the same celebration and **Getting
    started**, whenever you want them;
  - **Help** (`widget:home_screen:help`): opens a popup explaining how to use the
    home screen (also **Home screen help** in the header's ⋮ menu);
  - **Home screen preferences** (`widget:home_screen:preferences`): opens the preferences page.
- **Welcome**: a click on the clock's welcome (or the Welcome widget) celebrates
  (the tile squashes, the tiles hop in a wave from it, fireworks, from
  `tgzr.libs.nice.tools.juice`) and opens **Getting started** ("Welcome to <org>"):
  first steps you tick when you consider them done, each tick celebrated, the last
  one with fireworks. Then the clock shows the time again; **Show the welcome
  message on the clock** in the preferences brings it back. The welcome and the
  ticked steps are part of the synced layout (`show_welcome`, `welcome_steps`).
- **Default layout**: until you change anything, the dock holds Help at the left,
  the Clock in the center and Preferences at the right, and the first screen holds a
  shortcut per installed app, then one for the client's Manage app.

## Editing

A right click (or a long tap) on free space, or **Edit home screen** in the header's
⋮ menu, enters the edit mode. While editing, the widgets do not get any event:

- click a free cell (**+**) to add a widget, or an app shortcut: a large window lists them
  all, with a search on their names, descriptions and apps;
- drag a widget to a free spot, on the screen or in the dock;
- a right click, a long tap or the widget's ⋮ opens **Edit** (the widget, its
  columns and rows, its options), **Move to…** (the dock or another screen) and
  **Delete**;
- the toolbar has **Add screen**, **Undo** (the last change), **Preferences** and
  **Done** (or Esc).

A change that does not fit (outside the grid, over another widget, smaller or
larger than the widget allows) is refused with a message.

**Preferences** (`/apps/home_screen/preferences`): the screens' columns and rows and
the dock's columns (shrinking is refused while widgets would fall outside), the
size of the widgets' text and icons (50% to 200%), the
opacity of the widgets' background and border (the widgets stay opaque), the
dock's height and background opacity, the dock's background in grey or in the
theme's chrome color (with its pattern; the dock's corners follow the theme's
radius), whether app shortcuts show a tooltip (the app's description; on by
default), and the screens: add, rename, recolor, reorder by dragging, delete (asks first if the
screen holds widgets; the last one stays). **Revert to default** drops your layout.

## Adding from other apps

**Add to Home Screen** shows where another app offers a widget for an item (an entity, a
folder...), and in the [App Drawer](../tgzr.edge.nice_apps.apps_drawer) on every app and widget:
it adds a tile to the current screen, in the first free place.

## Storage

The layout is the user document `home_screens` (D62): saved on this machine at once
and synced by the org to your other machines. A widget whose app is not installed
here keeps its place and shows as "not installed". The last shown screen is kept per
machine in `<home>/orgs/<org>/people/<person>/apps/home_screen/local.json`.

## For widget authors

Declare a widget's title, icon, sizes and options (client API 2.4), and make it fill
the element it is built in, as a tile can have any span:

```python
class Options(BaseModel):
    limit: int = 3


@app.widget("latest", title="Latest", icon="notes", size=(2, 2), min_size=(2, 1), options=Options)
def latest(options: Options) -> None:
    with ui.column().classes("w-full h-full"):
        ...
```

See the `tgzr-nice-app` skill of tgzr.edge.nice_client.

## Development

From the development workspace (`workspace_dev`):

```sh
.venv/bin/python -m pytest ../packages/tgzr.edge.nice_apps.home_screen/tests
```
