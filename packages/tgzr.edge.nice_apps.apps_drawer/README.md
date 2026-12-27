# tgzr.edge.nice_apps.apps_drawer

An app drawer for [tgzr.edge.nice_client](../tgzr.edge.nice_client): a tab in the right
drawer, on every page, with every installed app and widget and your favorites. It has no page.

- **Favorites**, at the top: a grid of tiles, as many columns as the drawer's width allows.
  An app's tile opens the app; a widget's tile is the live widget, at its default size. Drag the
  tiles to reorder them. A tile wider than the grid takes the whole width.
- **Apps and widgets**, below: the apps with a page, then the widgets, by title. The search
  above filters this list only. A click opens the app, or shows the widget in a popup, with a
  star to add it to your favorites or remove it. As the drawer gets narrower, the list shows
  icons, names and descriptions, then icons and names, then icons only, with the rest in a
  tooltip. The arrow beside the search hides the list and the search; the one at the bottom
  of the tab brings them back.
- **Menu**: a right click (a long press on a touch screen) on an app or a widget, in the list
  or in the favorites: **Add to favorites** or **Remove from favorites**, **Add to Home
  Screen** (from [home_screen](../tgzr.edge.nice_apps.home_screen), when it is installed), and
  the actions other apps add.
- **App Drawer widget** (`widget:apps_drawer:drawer`): opens the favorites in a card, with the
  same menus and drag and drop. It cannot be a favorite itself.

Widgets always use their default options and size. A widget made for an item (it declares
`item=`, as an entity's tile does) shows nothing without it, so it is not listed: add it from
that item's own menu.

On a touch screen, hold a tile for a moment and move it to drag it, hold it longer without
moving to open its menu, and swipe to scroll.

## Storage

The favorites are the user document `favorites` (D62): their keys in order, `app:<name>` or
`widget:<app>:<name>`, saved on this machine at once and synced to your other machines. A
favorite that is not installed on a machine keeps its place and is not shown there. Whether the
list is collapsed is the user document `panel`.

## Adding actions

Two action contexts (V3-D58), the same in the list and in the favorites:

| Context | Item |
|---|---|
| `apps_drawer.app_menu` | the `NiceApp` |
| `apps_drawer.widget_menu` | the widget's id (a `str`) |

This app and the home screen do not depend on each other: the home screen names these contexts
in its **Add to Home Screen** action.
