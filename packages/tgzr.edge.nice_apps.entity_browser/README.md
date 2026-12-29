# tgzr.edge.nice_apps.entity_browser

A NiceApp (client API 4) to browse the org's entities in columns, like a file
browser's column view: the root entities, then the children of the one you
click, and so on. A top bar has the display options, the selected entity's path
and a search field; a right pane shows the selected entity's details, with
"Make current" to make it the client's current context. The page opens on
the client's current context. Drag a column's right edge to resize it (new
columns start at the default width, a setting); click the selected entity
again to show or hide the details pane, styled like a drawer (`tgzr-drawer`).

The search (Enter in the field) can be limited to one entity type and to the
entities under the selected one (the two buttons in the field). Its results
open above the columns, beside the details pane, a page at a time (the page
size is a setting); clicking a result selects it like a click in a column, and the
results stay until their close button or Escape.

It only uses the `entities` queries (`children`, `search`, `path`, `types`):
the org filters every row by read access, so it shows what the user can read.
The display options are a user document (`settings`), edited from the top bar
or the Preferences page.

Optional: install it from the hub. It is not provided to every member.

## Actions (V3-D58)

Other packages add actions to two contexts of this app (client API 3.2):

- `entity_browser.detail_pane` (a toolbar in the details pane, item: the selected entity's `EntityRef`);
- `entity_browser.entity_menu` (a menu on right click on an entity in the columns, item: its `EntityRef`).

Its own actions, in its two contexts and wherever another app shows an entity: entity paths
(`manage.entity_path`), Native Apps' Environments page (`native_apps.environment_user`), and the
entity menu of any app (`*.entity`):
**Make current** (the entity becomes the client's context; greyed out when it already is), and,
in those other apps only, **Show in Entity Browser**: it opens the Browse page on
the entity, `/apps/entity_browser/?entity=<id>`, without changing the client's context.

The Browse page keeps its selection in the address: each entity selected pushes
`?entity=<id>` (`?entity=` empty: the org's roots), so Back returns to the previous selection
instead of leaving the page; without `?entity` the page opens on the client's context.
