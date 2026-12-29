---
name: tgzr-nice-app
description: Write a NiceApp, an app plugin for the tgzr org client (tgzr.edge.nice_client, client API 4) built with NiceGUI, with pages, header items, a header menu, a right-drawer panel, widgets, a shell layout, lifecycle handlers, the current entity context, the Host service and the local agent. Use when creating or changing a tgzr desktop app or client plugin, calling the org from the desktop UI, keeping user settings or other per-user data (user documents), storing an app's files in the tgzr home, testing an app, or deploying it to an org's members.
---

# Writing a NiceApp for tgzr.edge.nice_client

The desktop client (`tgzr.edge.nice_client`, NiceGUI) shows one org. Apps
come from **app plugins**: installed packages with an entry point in the
`tgzr.edge.nice_client.plugins` group. Start from the reference app,
[tgzr.edge.nice_apps.example](https://github.com/tgzr-org/tgzr.core/tree/main/packages/tgzr.edge.nice_apps.example):
a notes app that uses every kind of handler.

## The client's shell

Every page belongs to an app, and the shell frames the **shown app**:

- **Header**: the org name and the shown app's title; back, home (`/`) and an app switcher
  (Home, then the apps visited since the client started, in visit order, each
  where it was left; a double click goes to the app shown before)
  centered over the middle third; on the right, every app's
  `@header` items; the shown app's `@header_menu` (⋮); the user's avatar
  (their OIDC UserInfo picture; a card with their name, email verification,
  groups and **Sign out**). When the header items do not fit they wrap and the
  header grows; the page area and the drawers start below it, so size a page
  from `q-page` (its min-height), never from a fixed header height.
- **Left drawer**: the shown app's pages that have a `title` and no path
  parameter.
- **Right drawer**: vertical tabs, one per app with a `@right_panel`; `app.show_right_panel()` opens it on the app's tab (client API 3.6).
- Both drawers are **resizable** by dragging their inner edge (220 and 300 px
  at first, 160 to 640 px); the width is the window's until the client
  restarts. Lay a right panel out for any width in that range.
- Three **toggle icons** at the top of the page area show or hide the left
  drawer (left), the header (centered) and the right drawer (right).
- **Theme**: the client applies the installed branding (logo and
  favicon: TGZR's unless the org deploys a branding package, D67, see the
  `tgzr-nice-ui` skill) and
  the user's theme on every page. The themes are the built-in ones and those
  installed packages declare (V3-D41, see "Themes from packages" in the
  `tgzr-nice-ui` skill); a new user starts on the branding's `default_theme`
  (TGZR without one). The user picks the theme and the mode
  (dark by default, light or auto) with the palette button in the header,
  and edits custom themes on Manage's **Themes** page; the choice is kept
  in a user document of the `manage` app (see "User documents"), so it
  follows the user to their other machines.

`layout=ShellLayout(...)` sets, per app, whether each part is open when the
app is first shown and whether its toggle icon is visible. The user's changes
are kept per app while the client runs, and restored when they come back to it.
`app.context.set_presenting(True)` (in a page handler, or an event handler of
the page) hides the window's header, drawers and toggle icons, for a slide show
or a full-page view; `set_presenting(False)` shows them again as they were.
The user's panel states do not change, and showing another app ends it. Use it
rather than CSS that hides the shell.

`/` shows the **launcher app**'s main page: the builtin `apps` app ("Hello, <name>" and a card per
app) unless an app calls `app.context.shell.set_launcher_app(name)` in
`@setup` or `@startup`. Setting another launcher than the one already set
raises `LauncherConflict` (in `@setup`, that refuses your app): only do it in
an app meant to be an org's home page. The client's own pages (overview,
context, attention, modules, environments, plugins, actions, packages,
updates, settings) are the builtin `manage` app's,
under `/apps/manage/...`; `apps` and `manage` are reserved names.

## Packaging

```toml
[project]
name = "acme.tickets_app"
dynamic = ["version"]
# No dependency on tgzr.edge.nice_client or nicegui: the client's venv provides them.
dependencies = []

[project.entry-points."tgzr.edge.nice_client.plugins"]
tickets = "acme_tickets_app:TicketsPlugin"

[dependency-groups]
dev = ["pytest>=8", "pytest-asyncio>=0.24", "tgzr.edge.nice_client>=0.107"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
addopts = "-p nicegui.testing.user_plugin"   # NiceGUI's user simulation
main_file = ""
```

Do add runtime dependencies your app needs that the client does not have
(e.g. `tgzr.libs.nice` for its elements). The client installs them with your
app.

## The app and its plugin

```python
from nicegui import run, ui
from tgzr.edge.nice_client.apps import NiceApp, Panel, ShellLayout, WidgetNotFound
from tgzr.edge.nice_client.plugins import AppPlugin

app = NiceApp(
    "tickets",  # in its URLs and widget ids: lowercase, digits, '_' or '-'
    title="Tickets",
    description="Acme support tickets",
    icon="confirmation_number",  # a Material icon name
    client_api=">=4,<5",  # client app API versions you support (client API 4)
    # Optional, these are the defaults except the right drawer: open on first show.
    layout=ShellLayout(
        header=Panel(open=True, toggle=True),
        left_drawer=Panel(open=True, toggle=True),
        right_drawer=Panel(open=True, toggle=True),  # default: Panel(open=False)
    ),
)


class TicketsPlugin(AppPlugin):  # the entry point target, built without arguments
    def get_app(self) -> NiceApp:
        return app
```

The client refuses a plugin, with the reason on Manage's Plugins page
(`/apps/manage/plugins`), if `get_app()` fails, the client's API version
(currently `4.0`) is outside `client_api`, its name is `apps` or `manage`, or
a `@setup` handler raises, or a service it requires cannot be given (see
"Services between apps"). A refused plugin does not stop the client.

## Handlers

| Decorator | When | Sync/async |
|---|---|---|
| `@app.setup` | once at load, before the client is ready; raising refuses the app | sync only |
| `@app.startup` | once per process, when the client is ready | both |
| `@app.connect` | each time a window or tab connects | both |
| `@app.page(path, title=None)` | a page at `/apps/<name><path>`; path parameters (`/items/{item_id}`) are passed as arguments; a page with a `title` and no parameter is listed in the left drawer while the app is shown | both |
| `@app.header` | in the header on **every** page, whichever app is shown; called with `(shown: NiceApp, path: str)` | both |
| `@app.on_org_events(*stream_types, debounce=0.3)` | the org's new events of those stream types (`"messages.Delivery"`), those received within `debounce` together, as a list of `StoredEvent`; only events the user may read arrive; one SSE connection per client serves every app (V3-D45). Refresh state and let pages follow | both |
| `@app.header_menu` | in the header's ⋮ menu while one of the app's pages is shown | both |
| `@app.on_live(topic)` | client API 3.6 (V3-D77): each live signal of `topic` (`{"topic", "object", "sender", "data", "ts"}`), never stored, for the objects watched with `app.context.live.watch(topic, object)` (`unwatch` to stop; `publish(topic, object, data)` is blocking; `online`: member ids online, focused ones included; client API 3.7, V3-D82: `presence` maps each member seen to `online` or `focused` (hidden members look offline), `focused`, the own `mode` / `mode_until` and `set_mode(mode, until)`, blocking). `org.presence` needs no watch. One `/live/stream` per client; a topic the org refuses (the member may not read its object) is dropped (`live.refused`) and the others followed, then asked for again when watched again or on sign-in | both |
| `@app.right_panel` | the app's tab in the right drawer, re-rendered on **every** page; called with `(tab: ui.tab, shown: NiceApp, path: str)` inside the tab's panel; the panel and the tab's children are cleared before each call | both |
| `@app.widget(name, title=, icon=, description=, size=, min_size=, max_size=, options=, item=, offered_in=, options_for=)` | a renderer other apps embed by id: `widget:<app>:<name>` | sync only |

```python
from pydantic import BaseModel, Field


@app.page("/", title="Tickets")
async def index() -> None:
    ui.label("Open tickets").classes("text-2xl")
    rows = await run.io_bound(_open_tickets)  # blocking calls go off the event loop
    for row in rows:
        ui.link(row["subject"], app.url(f"/tickets/{row['id']}"))


@app.page("/tickets/{ticket_id}")
def ticket(ticket_id: str) -> None:
    ui.label(ticket_id)


@app.header
def counter(shown: NiceApp, path: str) -> None:
    if shown is app:
        ui.chip("Tickets", icon="confirmation_number")


@app.right_panel
def mine(tab: ui.tab, shown: NiceApp, path: str) -> None:
    with tab:  # the tab itself: a badge
        ui.badge("3").props("floating")
    ui.label("My tickets")  # the panel's content


class OpenCountOptions(BaseModel):  # every field has a default
    limit: int = Field(default=5, ge=1, le=50, description="Tickets counted")


@app.widget(
    "open_count",
    title="Open tickets",
    icon="confirmation_number",
    description="How many tickets are open.",
    size=(2, 1),
    options=OpenCountOptions,
)
def open_count(options: OpenCountOptions) -> None:
    with ui.column().classes("w-full h-full items-center justify-center"):  # fill the tile
        ui.label("...")
```

- Handlers take no context argument: they read `app.context`, which holds
  `home` (`HomeManager`, `None` only in tests), `org_url`, `session`,
  `nicegui_app`, `manager` (every loaded app: `manager.apps`, the builtin
  `apps` and `manage` first) and `shell` (`set_launcher_app`).
- Links: `app.url("/tickets")` gives `/apps/tickets/tickets`.
- Widgets: `app.render_widget("widget:other:summary", limit=3)` renders another
  app's widget, or raises `WidgetNotFound`; `app.has_widget(id)` checks first.
- **Offered widgets** (client API 3.3): give `item=` (a type), `offered_in=` (action context
  names or patterns, as an action's `contexts`) and `options_for=` (item -> your options
  model), all three, with `options=`. A host finds them with `app.widget_offers(context, item)`;
  the home screen's **Add to Home Screen** action shows there and adds the widget to the
  current screen with `options_for(item)`. Neither app imports the other:
  ```python no-check
  @app.widget("folder", title="Storage folder", options=FolderTile, item=StorageItemRef,
              offered_in=["storage.folder_menu"],
              options_for=lambda ref: FolderTile(storage=ref.storage, path=ref.path))
  ```
  No `offered_in`: the widget is only added by hand, from the home screen or the App Drawer.
  With `item=`, the App Drawer does not list it: it needs settings to show something. A shortcut tile may
  offer a `color` option (a CSS color, `Annotated[str, ColorField.Options()]`) for its icon.
- Widget metadata (since client API 2.4): a home screen
  (`tgzr.edge.nice_apps.home_screen`, the client's launcher when installed)
  lists widgets by `title`, `icon` and `description`, places them at `size`
  (`(columns, rows)` of its grid, default `(1, 1)`), lets the user resize them
  within `min_size`/`max_size` and edit their `options` model with a form.
  A widget with `options` is called with one argument, the validated model
  (`render_widget` kwargs are validated against it, `WidgetOptionsInvalid`
  if they do not fit); without, with the kwargs as before. Every option needs
  a default. **A widget must fill the element it is built in** (`w-full h-full`):
  a tile can have any span, and its content is clipped to it.
  To fit text to the tile, let the browser do it: make the widget's root a
  CSS size container and size the text in container units, e.g.
  `root.style("container-type: size;")` and, on the label,
  `font-size: max(min(20cqw, 70cqh), min(20cqw, 1.5rem))` (the second term
  keeps it readable where the parent gives no height, as on a page, where
  `cqh` is 0). It follows every resize with no server round trip. A widget is
  not told its span or pixel size (the example's `clock` does this).
  `app.widget_info(id)` and `app.context.manager.all_widgets()` give the metadata.
  The client's own: `widget:manage:update_tag` (a chip while an update
  waits) and `widget:manage:theme_selector` (the palette button), which
  Manage shows in the header.
- Mark elements you test with `.mark("tickets-...")`.
- Theming: never call `ui.dark_mode`, `ui.colors`, a `ThemeManager` or a
  branding's `apply()` in your pages: the client does it. Style with the
  theme's colors (`color="primary"`, `text-negative`, `bg-info`,
  `opacity-60`...), not fixed ones (`color=white`, `bg-orange-100`,
  `text-gray-800`): the user can switch to a light or a dark mode and to
  any theme, and header items sit on the theme's chrome color.

## Services between apps

An app can offer a typed service to other apps (since client API 2.5,
`client_api=">=4,<5"`). The **base app** defines the contract, an abstract
subclass of `Service`, and its own implementation:

```python
from abc import abstractmethod
from tgzr.edge.nice_client.services import Service, ServicePriority


class TicketService(Service):  # the contract
    @abstractmethod
    def open_count(self) -> int: ...


class DefaultTickets(TicketService):  # built once, with the providing app
    def open_count(self) -> int:
        return len(self.provider.context.session.query("tickets.open_tickets", {}))


app.provide(TicketService, DefaultTickets, priority=ServicePriority.DEFAULT)
```

A **consumer** adds the base app's package to its `dependencies` (its version
range is the contract's version: the org's resolution checks it), imports the
contract and asks for it at module level:

```python
from acme_tickets_app.services import TicketService

tickets = app.require(TicketService)


@app.page("/")
def index() -> None:
    ui.label(str(tickets.get().open_count()))  # typed: a TicketService
```

**Another implementation** comes from an app that also requires the base
package and implements the contract (subclass the contract; subclassing the
base app's implementation works but ties you to its internals):
`app.provide(TicketService, AcmeTickets)`.

- The client binds the provider with the highest `ServicePriority`:
  `DEFAULT` (the base app's own) < `PROD` (the default of `provide`) < `BETA`
  < `DEV`. Two providers at the highest priority are a **conflict**: the apps
  requiring the contract are refused, naming both, until one is removed.
- An app requiring a contract nobody provides is refused, and so, in turn, are
  the apps using the services it provides. Apps depending on each other
  through services in a cycle are refused. Manage's Plugins page lists every
  service, its provider, the other providers and the apps using it.
- `@setup`, `@startup` and `@connect` run with providers before their
  consumers. A provider whose `@setup` fails is refused; its consumers get the
  next provider, or are refused when none is left.
- `get()` gives one instance per process (`self.provider` is its provider: the app). It
  raises `ServiceNotReady` before the provider's `@setup` ran (do not call it
  at a module's top level), `ServiceMissing` or `ServiceConflict`.
- Tests: `NiceAppManager(report, services={TicketService: FakeTickets(app)})`
  gives an implementation of your own, no provider needed.

**Services for every runtime (V3-D48).** The mechanism is `tgzr.libs.services`
(no dependencies; `tgzr.edge.nice_client.services` re-exports it), shared with
native apps and scripts (`TGZR_SERVICES=1`). A service that must also
work outside the client goes in a **service package**, in a module that imports
no UI toolkit:

```python
# studio_naming/services.py
from tgzr.libs.services import Provide, ServicePackage

package = ServicePackage("studio_naming", provides=(Provide(NamingService, StudioNaming),))
```

```toml
[project.entry-points."tgzr.edge.services"]
studio_naming = "studio_naming.services:package"
```

- The client binds service packages with the apps, in one resolution, and sets
  them up first (`NiceAppManager(report, packages=[...])` in tests).
- A service package's implementation gets a provider with only `name` and a
  `context` with `session` and `entity` (`self.provider.context.entity`), in the
  client too: code that reaches for `host` or `agent` fails in your client
  tests, not later in Blender.
- Read `session` and `entity` when a method is called, never in `__init__`:
  the implementation is built once and the user changes context. `session` is
  `None` in an offline client.

### Installing packages from an app

The builtin `manage` app provides `PackageInstaller`
(`tgzr.edge.nice_client.installer`, since client API 2.6; installs are overlay locks in 3):
one call adds or removes one of the user's packages, builds the next venv and
checks it; nothing changes when it fails. The user then restarts.

```python
from nicegui import run
from tgzr.edge.nice_client.installer import InstallError, PackageInstaller, PackageState

installer = app.require(PackageInstaller)


async def get(name: str) -> None:
    inst = installer.get()
    if inst.unavailable():  # a sentence: signed out, an update running...
        return
    try:
        await run.io_bound(inst.install, name)  # blocking: minutes at worst
    except InstallError as e:
        ui.notify(e.message)  # plain words; e.details is uv's text
```

`status(name)` gives a `PackageState`: `AVAILABLE`, `INSTALLED` (the user's),
`PROVIDED` (the client, an org plugin or a dependency: not removable),
`INSTALL_PENDING` or `REMOVE_PENDING` (until the restart), and `editable`, the
source folder of an editable install (else None). `dev_environment()` is True
under `tgzr --dev-repo`: the client runs the repository's `.venv`, so changes
are saved but only apply when TGZR runs without it (no restart is offered).
`indexes()` lists
the package indexes, `restart_needed` and `restart()` finish the job. The hub
(`tgzr.edge.nice_apps.hub`) is built on it.

## Pages that need an org module

An app installs and loads whatever modules the org has (V3-D40). A page that
calls a module's queries or commands (its contract package) guards itself, so
the user reads one clear message instead of "The org refused: unknown query":

```python
@app.page("/board")
async def board() -> None:
    if not await app.modules_available(["tasks>=1.0,<2"]):
        return  # the page says what is missing and to ask an org admin
    ...
```

Specs are a module **namespace** and **module versions** (the `version` of
`Module(...)`, which the org publishes in `GET /info`), not package names or
versions. `await app.missing_modules(specs)` returns the unmet ones in words
(`"tasks (not installed)"`, `"tasks>=1.0 (the org has 0.9)"`) for your own UI;
it raises the session's exceptions where `modules_available` shows them. The
org's module list is kept 30 s (`MODULES_TTL`). Pages that do not need the
module stay usable: do not guard the whole app.

## Actions (V3-D58, client API 3.2)

Actions are commands a package adds to **other apps' pages**, in the places those apps offer
(**action contexts**). Declare `client_api=">=4,<5"`.

**Offer a context** (a host app): declare it at module level, place it in a page. Its name
(`<app>.<name>`) and item type are part of your app's API.

```python no-check
from tgzr.edge.nice_client.actions import ActionBar, ActionContextMenu, ActionMenu, ActionSlot

detail = app.action_context("detail_pane", kind="toolbar", item=EntityRef, title="Entity details")
rows = app.action_context("entity_menu", kind="menu", item=EntityRef)


@app.page("/")
def page() -> None:
    ActionBar(detail, item=lambda: state.current)  # a button per action
    with ui.item("SH010"):
        ActionContextMenu(rows, item=ref)  # right click on the row
    with ui.button(icon="more_vert"):
        ActionMenu(rows, item=ref)  # opened by the button
```

`kind`: `"toolbar"` (`ActionBar`, markers `action-<id>`), `"menu"` (`ActionMenu` in a button,
`ActionContextMenu` on right click; markers `action-menu-<id>`) or `"widget"` (`ActionSlot`: each
action renders its own widget). `item` and `selection` are values or callables read at render time;
`element.refresh()` renders again. `has_candidates(context)` tells whether any action may apply
(skip per-row menus otherwise).

`ActionMenu(context, item=..., also=[(other_context, other_item)])` (client API 3.4): the other
contexts' actions follow in the same menu, after a separator. Declare a second context whose
item is an `EntityRef` (e.g. `entity_collections.member_entity` beside `member_menu`'s
`MemberAt`) so actions written for an entity (Show in Entity Browser) can list it.

**Contribute an action**, from an app (`@app.action`) or an **action package** (no app):

```python no-check
from tgzr.edge.nice_client.actions import ActionCtx, ActionPackage, ActionResult, action


@action(
    "assign_task",
    title="Assign a task",
    icon="assignment_ind",
    contexts=["entity_browser.*"],
    item=EntityRef,
    entity_types=("shot",),
    modules=["tasks"],
    group="tasks",
    order=100,
)
async def assign_task(ctx: ActionCtx) -> ActionResult | None:
    values = await ctx.ask(AssignForm, title="Assign")  # a PydanticDialog; None: cancelled
    if values is None:
        return None
    task = await run.io_bound(assign, ctx.app.session, ctx.item, values)
    return ActionResult.notify(f"Task {task} assigned")


package = ActionPackage("studio_tasks", actions=[assign_task], client_api=">=4,<5")
# pyproject.toml: [project.entry-points."tgzr.edge.actions"]  studio_tasks = "studio_tasks.actions:package"
```

**Tools for your module's settings key** (V3-D74): the Settings app
(`tgzr.edge.nice_apps.settings_editor`) offers `settings_editor.key_toolbar` (above a key's tab)
and `settings_editor.compare_toolbar` (above its Compare table, selection: the selected children
as `EntityRef`). Their item is `SettingsKeyAt(key, at, has_changes)` from
`tgzr.orgs.contract.builtins.settings` (`at`: the level, None for the org root). Filter on your
key with `when=lambda ctx: ctx.item.key == "acme.project"`; actions see saved values only, so
refuse with `enabled=lambda ctx: "Save first" if ctx.item.has_changes else True` when it matters.

- **The host renders actions** from `title`, `icon`, `tooltip`, `group` (menu sections) and `order`
  (higher first, ties by id); only a `widget=True` action renders itself (`render(ctx)`).
- **Matching:** `contexts` (names or globs), `item` (the context's item type), `entity_types`,
  `selection` (`"none"`, `"one"`, `"many"`, `"any"`), `modules` (org module specs: hidden when the
  org lacks them), then `when(ctx)`. They run on every render: keep `when` and `enabled` quick, never
  call the org there. `enabled(ctx)` returning a string greys the action out with that reason.
- **`ActionCtx`:** `app` (the app context: `session`, `entity`, `agent`, `host`...), `context`,
  `item`, `selection`, `await ask(Model, title=, values=)`, `with progress(title, total) as p:
  p.update(done)`.
- **`ActionResult`:** `navigate(url)`, `refresh_page()`, `refresh_actions()`, `notify(text, type)`
  (the first three also take `notify=`).
- **Errors** never break a page: a failing `when`, `enabled` or `render` hides or marks the
  action; a failing `execute` shows "<title> failed". Each is logged and counted on Manage's
  **Actions** page, where each user switches actions off (the `manage/actions` user document). A
  refused action package (client API, not an `ActionPackage`, a taken name) is on the Plugins page.
- **Tests:** `await run_action(manager, "studio_tasks.assign_task", context="entity_browser.detail_pane",
  item=ref, answers={AssignForm: AssignForm()})` runs it with `ask` answered (None: a cancel);
  `NiceAppManager(report, action_packages=[package])` binds a package without an entry point.
- Contexts the client offers: `manage.context` (the Context page), `manage.entity_path` (every
  entity path's codes, in every app: list it to act on any entity shown; client API 3.5),
  `entity_browser.detail_pane`, `entity_browser.entity_menu`. The App Drawer
  (`tgzr.edge.nice_apps.apps_drawer`) offers `apps_drawer.app_menu` (item: the `NiceApp`) and
  `apps_drawer.widget_menu` (item: a widget's id, a `str`). Not actions: Messages' remote UI actions (V3-D45).
- **An entity's menu, in any app.** An app that shows an entity names its menu `entity`:
  `app.action_context("entity", kind="menu", item=EntityRef)`. An action for any entity lists
  `"*.entity"` (with `item=EntityRef`, so it stays out of an `entity` context about something else), next
  to the other places it wants, such as `manage.entity_path` and `entity_browser.entity_menu`, which
  `*.entity` does not match. *Make current*, *Show in Entity Browser*, *Open in <app>* and *Talk about
  this* do: an app that follows the convention gets them.
- Talky (`tgzr.edge.nice_apps.talky`, V3-D76) adds "Talk about this" to every context whose item is
  an `EntityRef`, and offers `talky.composer` (a toolbar beside the message box, item:
  `tgzr.edge.nice_apps.talky.ConversationRef` with `entity_id` and `asked_entity_id`), `talky.conversation` (the menu beside a conversation's title, item: its `ConversationRef`, so not every entity action), `talky.entity` (the menu of an entity named in a message, item: `EntityRef`: entity actions list there; it drops from the chip). Talky offers a `conversation` home screen widget for `ConversationRef` in `talky.conversation` (Add to Home Screen) and `talky.message_hover` (the icons shown when the pointer is on a message, same item as the next one: for what is done often) and `talky.message` (a message's menu, item:
  `tgzr.edge.nice_apps.talky.MessageRef` with `id`, `entity_id`, `author`, `mine`, `deleted`,
  `thread_root`, and `view`: the conversation view showing it, so an action acts on the drawer's
  or the page's conversation, whichever the menu belongs to). Link to a message with `/apps/talky/c/<entity_id>?m=<message_id>` (and
  `&t=<thread_root>` for a message in a thread).

## Mentions

People, groups and entities named in a text or picked in a field (V3-D45),
with `tgzr.libs.nice`'s components (see `tgzr-nice-ui`) and the client's
suggestions over the org:

```python no-check
from tgzr.edge.nice_client.mentions import org_suggest
from tgzr.libs.nice.controls.mentions import MentionInput, MentionPicker, mentions

suggest = org_suggest(app.context.session)
to = MentionPicker(suggest, kinds={"member", "group"}, label="To")  # to.picked
body = MentionInput(suggest, label="Message")  # body.text keeps the tokens
```

`org.lookup` (any member) gives member and group names (never emails) and a
group's members; entities come from `entities.search`. Both only answer with
what the user may read. Up to 50 of each; typing `projB/bob` finds bob below
projB (V3-D72).

A field prefilled with ids shows names with `org_resolve` (`org.lookup(ids=...)`
for people and groups, the path for an entity; an id the org does not know keeps
its id as label):

```python no-check
from tgzr.edge.nice_client.mentions import org_resolve

to = MentionPicker(suggest, label="To", value=await org_resolve(session, ["member:42", "group:layout"]))
```

### Sending messages from an app

The Messages app (`tgzr.edge.nice_apps.messages`, deployed with the org's
`messages` module) provides `MessageService`. Depend on the package and
require the service:

```python no-check
from tgzr.edge.nice_apps.messages.service import MessageService

messages = app.require(MessageService)

await run.io_bound(messages.get().send, ["group:layout"], "Render done", "SH010 is rendered")
await messages.get().compose(to=["member:42"], subject="Notes on SH010", entity_id=shot_id)  # the dialog
```

`send` runs the org's `messages.Message.send` as the user, with their
permissions; a remote UI body (`body_format="remote_ui"`) also needs
`messages:send_ui` (org admins, and whoever holds `org:self#messages:ui_sender`,
such as `org:self#messages:ui_sender@service:<client id>`). Outside the desktop (reactions, reactors), use the
command from `tgzr.orgs.modules.messages.contract`.

## A page's state in the address (client API 3.4)

A page that changes what it shows in place (a selection) puts it in the address so Back
returns to the previous state: `push_address(app.url("/?entity=<id>"))` from
`tgzr.edge.nice_client.address`. The page is not drawn again; Back draws the previous
address's page (its query parameters differ). `replace=True` for the page's first state
when its address did not say it. `ui.navigate.to` would draw the page again at once.

## An entity's path to walk and act on (client API 3.4, actions 3.5)

`EntityPath` shows an entity's path (`PX / EP01 / SH010`): a code goes up to
that entity, each `/` lists the children of the code before it by name (the
next code's siblings; the last `/`: the entity's children)
(`tgzr.libs.nice`'s `PathCrumbs` over `entities.path` / `entities.children`):

```python no-check
from tgzr.edge.nice_client.entity_path import EntityPath

chain = await io(session.q, entities.path, {"id": at})  # with the page's other data
EntityPath(session, chain, on_pick=lambda e: ui.navigate.to(f"/apps/mine/?at={e.id}"), top=root_id)
await EntityPath.load(session, at, on_pick=...)  # or: it reads the path first
```

`on_pick` gets an `EntityRef` (with its readable path). Codes above `top`
show but are not picked. Markers: `entity-path-crumb-<i>`, `entity-path-under-<i>`,
`entity-path-child-<code>` (`marker=` to change the prefix).

**Actions** (client API 3.5, declare `client_api=">=4,<5"` to rely on them): a right click
on each code opens that entity's actions, and an arrow after the last code
(`entity-path-actions`) opens the same menu; items `action-menu-<id>`. Codes above `top` have
none. `actions=` chooses the context:

```python no-check
from tgzr.edge.nice_client.entity_path import ENTITY_PATH_CONTEXT

EntityPath(session, chain, on_pick=go)  # default: manage.entity_path, shared by every app
EntityPath(session, chain, on_pick=go, actions="mine.run_entity", also=[(ENTITY_PATH_CONTEXT, None)])
EntityPath(session, chain, on_pick=go, actions=None)  # no menu: a path only to walk
```

In `also`, an item `None` takes each code's entity. An action listing `manage.entity_path`
(with `item=EntityRef`) appears on every entity path: Make current and Show in Entity Browser
do.

## How your app looks in the hub

The hub (D70) lists every package with an app, branding or theme entry point on the
org's package indexes, and advertises org modules and reactors (V3-D42: badged,
filtered by type, not installed from it). An action package or a service package
without an app (`tgzr.edge.actions`, `tgzr.edge.services`) is an **extension**
(V3-D59): listed and installed like an app, but only when it ships hub data (a
package holding an org module or a reactor is never an extension). Put a `tgzr_hub_data.toml` next to your package's
`__init__.py` (shipped in the wheel) for its store page: `title`, `tagline`,
`publisher`, `icon` and `screenshots` (files next to it, e.g. in
`hub_assets/`), `topics`, `provides` (what it adds, in plain words for users),
`description`, `[links]`, and `deprecated` when it should no longer be installed (why, and
what to use instead: a "Deprecated" badge, never featured). Every field is optional and falls back to the
package metadata (README, pyproject `description`, authors, `project_urls`).
**Services** (V3-D43): `uv run tgzr.tools.devops hub-data sync` writes the
`[services]` your apps provide and require (from `app.provide` /
`app.require`, imported in your project's environment); reword their titles
for users there, and run it again after changing services: `hub-data check`
fails when they no longer match the code. The hub shows both sides, linked to
the apps that use or provide the same contract. The same command writes the
**actions** (`[actions."<provider>.<id>"]`: title, contexts) of your apps and
action packages, and the **action contexts** your apps offer
(`[action_contexts."<app>.<name>"]`: title, kind, item, selection), service
packages' services included; the hub shows "Adds: ..." with the apps offering
those places, and on a host app the packages adding actions to it.
Declare what your pages need from the org, for the hub to show (information
only, nothing is blocked): `org_modules = ["tasks>=1.0"]` (the specs your pages
check; the hub warns when the user's org lacks one) and a `[permissions]` table,
permission → why in words (`"tasks:write" = "Assign tasks to people"`): the hub
asks the org (`access.check` on `org:self`) and marks those granted to the user
on `org:self`, through the org relations bound to them. Name permissions, never
groups or relations: each org grants them its own way.
`uvx tgzr.tools.devops hub-data init` writes one, `hub-data check` builds the
wheel and shows what the hub will show. Write for users, not developers: no
package names or API words in the title, tagline or provides.

## The context, the Host service and the agent

The user picks a **context**: an entity of the org (a project, a shot, a task... only those
they can view), on Manage's Context page or with the entity browser's action ("Make current"), kept in
the `manage/context` user document. The entity browser shows it in the header
(`widget:entity_browser:context`, its setting "context in header"). Apps read it and follow it:

```python
from tgzr.orgs.contract.builtins.entities import EntityRef  # also re-exported by tgzr.edge.nice_client.context


@app.on_context_change  # sync or async, in the event loop, outside any page
def changed(entity: EntityRef | None) -> None:
    state.revision += 1  # let open pages follow with a timer or a binding


@app.page("/", title="Here")
def here() -> None:
    entity = app.context.entity  # EntityRef(id, type, code, path, name) or None
    ui.label(entity.label if entity else "Pick a context in the header")
```

`EntityRef` is the same class in NiceApps, native apps and scripts (V3-D51), so a
studio library can take one from any of them. `path` is readable (codes joined by
`" / "`, root first); `EntityRef.from_row(row, path)` and `EntityRef.from_path(rows)`
(an `entities.path` result) build one from the org's rows; `to_json` / `from_json`
store it. `attributes` holds the entity's attributes when the reference was built from the org's
rows, `None` when they are not known (a stored context, an id alone): read the entity then. They
do not count when two references are compared, and `to_json` leaves them out.

`app.context.agent` is the local agent (`None` when the client was not
started by TGZR): `agent.processes()` lists the runs it started (native apps start
theirs through the Native Apps service), `agent.process(run_id, wait=60)`, blocking,
gives a run's `exit_code`, `output` log and `result` file, and `agent.environments()`
lists this computer's environments (the org clients' UI environments).

**Settings (V3-D49, client API 3.1: declare `client_api=">=4,<5"`):** `app.context.settings(ref)` gives a module's settings key for the current
context (the org root's without one), typed: `app.context.settings(acme.project).fps`. Values are
folded down the entity tree by the org and cached until settings change; follow changes with
`@app.on_org_events("settings.Value")`. Blocking on a cache miss: call it from `io_bound` in async
handlers. Keys are declared by org modules, so an app using settings needs its module on the org:
guard its pages with `app.modules_available([...])` and name it in `org_modules` (hub data). The
worked example is `tgzr.edge.nice_apps.entity_settings_example` with its module
`tgzr.orgs.modules.entity_settings_example` (a color and a tag list per entity: where each field
comes from with `session.settings_explain`, "Set here" and "Reset to inherited").
To edit one settings field as the Settings app does (client API 3.8: declare
`client_api=">=4,<5"`), read its key's schema from `settings.keys`, pick the field with
`tgzr.edge.nice_client.settings_schema.fields_of(key.schema_)`, read the rows of its hints'
queries (`info.queries()`) into a `settings_editors.Hints`, and build it with
`settings_editors.make_editor(info, value, marker, hints)`; `editor.value()` gives the JSON value
or raises `EditorInvalid`. A color field (`"format": "color"`) gets a color picker, an
`x-tgzr-choices` field a select. `tgzr.edge.nice_apps.entity_collections`' settings cells do it.

The **Host service** is what an app asks of the window it runs in. Require it
at module level; never use pywebview or `app.native` (removed in client API 3):

```python
from tgzr.edge.nice_client.host import Host, HostUnavailable

host = app.require(Host)


def done(title: str) -> None:
    try:
        host.get().notify(title, "finished", urgency="normal")
    except HostUnavailable:  # headless (--no-ui): pickers and links raise
        pass
```

`host.get().kind` is `"desktop"` (the TGZR window: native notifications, the
org's rail badge with `set_badge`, native file dialogs), `"browser"`
(development) or `"headless"`. It also has `open(url_or_tgzr_link)`,
`pick_files()`, `pick_folder()`, `reveal(path)` and `set_title()`.

## Calling the org

`app.context.session` is the client's `OrgSession` (`tgzr.orgs.connect`) on
the user's own identity: tokens come from the agent's broker, the client
never refreshes them. Calls block, so run them with `run.io_bound`. Use the
module's contract for typed calls:

```python
from tgzr.orgs.contract.builtins import entities


def _children(parent_id: str | None) -> list:
    session = app.context.session
    if session is None or not session.signed_in():
        return []
    return session.query(entities.children, {"parent_id": parent_id})


def _close(ticket_id: str) -> None:
    app.context.session.command("tickets.Ticket.close", {}, aggregate_id=ticket_id)
```

Errors are `tgzr.orgs.contract.ProblemError` (`session.q` / `session.c` turn
them into the client's `NotSignedIn`, `NotAMember`, `OrgUnavailable` and
`QueryFailed`). Who the user is: `session.groups()` and `session.relations()` (their
relations on `org:self`, client API 4.0; there are no roles). They choose what everyone sees
them as in this org in the user card (`session.set_display_name(name)`): show the names the org
gives (`org.lookup`), never the sign-in's. The org checks every
call's permission: show a clear message when it refuses one, and do not hide
the UI based on guesses about permissions.

## User documents

What the app keeps **for its user** (settings, a layout, recent items) goes
in user documents: named pydantic models, stored in the app's folder and
synced by the org to the user's other machines and clients. Needs
`client_api=">=4,<5"`.

```python
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.user_documents import DocumentInvalid


class Prefs(BaseModel):  # every field has a default
    page_size: int = Field(default=20, ge=1, le=200)
    newest_first: bool = False


prefs = app.document("prefs", Prefs)  # at module level; an app may declare several


def current() -> Prefs:
    try:
        return prefs.load()  # the defaults until something is saved
    except DocumentInvalid:  # damaged, or saved by another version of the app
        return Prefs()


prefs.save(Prefs(page_size=50))  # here at once; the org gets it a moment later
prefs.delete()  # "Revert to default": here, then everywhere
prefs.exists()  # False until saved, and once deleted


@prefs.on_change  # another machine changed or deleted it
def _(value: Prefs) -> None:
    state.prefs_changes += 1  # outside any page: note it, pages follow (ui.timer, bindings)
```

- **Local first.** `load`, `save` and `delete` only touch a file
  of the person signed in
  (`<home>/orgs/<org>/people/<person>/apps/<app>/documents/<name>.json`): they are fast, work
  offline and never raise for the org. Call them directly, no `run.io_bound`.
- **Synced by the client**, at start once signed in and about two seconds
  after a change. The org identifies a document by (member, app, name) and
  counts its revisions. Changed here only: pushed. Changed on another
  machine: pulled, then `on_change`. Changed on both: **the org's wins** and
  the local change is dropped, so keep documents small and save whole,
  consistent values.
- **Only what differs from the defaults is stored** (`load()` fills in the
  rest). Changing a default in a new version of the app therefore applies to
  every user who never set that value.
- **`DocumentInvalid`** is raised by `load` and `exists`, never hidden: decide
  what your app does (use the defaults, offer a "Revert to default" button
  that calls `delete()`). Changing a model: add fields with defaults; a
  renamed or retyped field makes older documents invalid.
- A document is one JSON object, 64 KiB at most on the org (its setting
  `USER_DOCUMENT_MAX_BYTES`). It is the user's personal data: encrypted in the
  org's log, erased with the member. It is not for data shared between
  members (that is an org module's job) nor for large files.
- A pydantic model edits well with `PydanticForm` from
  `tgzr.libs.nice.controls.pydantic_ui` (`PydanticForm(prefs.load(),
  on_submit=prefs.save)`).

The example app's Preferences page (`tgzr.edge.nice_apps.example`) shows all of it.

## Files

Store the app's other files under `app.context.runtime.apps_dir() / app.name`
(`<home>/orgs/<org>/people/<person>/apps/<app>`, the folder of the person signed in;
`None` in tests and while nobody is signed in: keep them in memory then).
Its `documents/` subfolder is the user documents': do not write there.

People may share a computer account and a home. **What one person did, read or typed
must never reach another**: only what is nobody's own (where a program is installed)
goes to `app.context.runtime.computer_apps_dir() / app.name`, which they share. Never
write elsewhere in the home.

One client process serves one person and one org, so module-level state is per person:
when somebody else signs in, the client starts again for them.

## Tests

Load the app through the client's own loader, and drive its pages with
NiceGUI's user simulation, under a test page standing in for the client's
shell:

```python
from importlib.metadata import EntryPoint

from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_client.app_manager import NiceAppManager
from tgzr.edge.nice_client.plugins import ENTRY_POINT_GROUP, load_plugins

EP = EntryPoint("tickets", "acme_tickets_app:TicketsPlugin", ENTRY_POINT_GROUP)


def test_the_client_accepts_it():
    report = load_plugins([EP])
    assert report.refused == []


async def test_index(user: User):
    manager = NiceAppManager(load_plugins([EP]))
    manager.setup(org_url="https://org.test")  # a bare ClientRuntime: no session, no agent
    await manager.startup()

    @ui.page("/")
    @ui.page("/{_:path}")
    async def root() -> None:
        async def enter(app) -> bool:
            return True  # False would skip the page (the client does when signed out)

        ui.sub_pages(manager.routes(enter))
        await manager.connect()

    await user.open("/apps/tickets")
    await user.should_see("Open tickets")
```

The example's `tests/test_app.py` also renders its header items, its menu
and its right panel. Render only your app's handlers there: the builtin apps
need a running client.

## Running it in a real client

Tests run in your project (`uv run pytest`). To see the app in a client, run
TGZR on a **development home** with your project's packages installed
editable into the org's UI environment:

```sh
tgzr --home-dir ~/tgzr_home_dev --org https://org.example.com --reload --dev-repo .
```

- `--home-dir`: a home of its own, not your daily one (also `TGZR_HOME`).
- `--reload`: the org client restarts when a `.py` file of an editable install
  changes, and the open page reconnects. The window and the Manage header say
  "reload mode". The agent runs one client per org: if the org's client was
  already running without `--reload`, stop it first (TGZR warns).
- `--web` (optional): the org client in a browser tab instead of the TGZR
  window.
- `--dev-repo <path>`: the repository's packages are installed editable into
  the UI environment (its lock hash is then `dev`, and Updates never offers
  to replace it).

**Your own packages** (Manage's Packages page, `/apps/manage/packages`) are
an overlay on the org's UI lock: the agent resolves them with the org's lock
as constraints and builds the environment in the background; the page shows
**Restart** once it is ready. The org's apps cannot be replaced from there.
Updates compare the org's lock with the one the agent last derived the
environment from (`ui_org_lock`, `ui_target` in `GET /clients`), never with
the running hash, which also has the user's packages. The client environment has no pytest and
none of your dev dependencies: do not run tests there.

## Deploying to an org's members

An org installs apps in its members' clients through a module's
`edge_requirements`: the module (`tgzr-org-module` skill) returns
`["acme.tickets_app>=1,<2"]` when the asking client is
`tgzr.edge.nice_client`. The org resolves it against its trusted indexes,
its UI lock (V3-D22) includes it, and each client offers a restart. Publish the app to the
same trusted index as the module (`tgzr-packaging-release` skill).

## Avatars, presence modes, silenced notifications (client API 3.7, V3-D81, V3-D82)

- **Avatars:** the org's built-in `avatar` module keeps each member's picture URL. Read them with
  `session.q(avatar.avatars, {"members": [...]})` (`from tgzr.orgs.contract.builtins import avatar`);
  no picture: show the member's initial. The client sets the signed-in member's picture from their
  OIDC profile after sign-in (the header shows it); `Profile.member` is their member id.
- **Presence modes:** the header's user card switches between Online, Focused (amber) and Hidden
  (seen offline), the last two for 1 h, 4 h or 8 h. Show others' modes from `app.context.live.presence`
  (green online, amber focused, grey offline) and follow `org.presence` with `@app.on_live`.
- **Silenced notifications:** the same card silences every app's `Host.notify` for 1 h, 4 h or 8 h:
  apps do nothing of their own (keep counting in badges).

## Terms of use (client API 3.6, V3-D78)

Before a command that requires an agreement (the org refuses it with the reason
`agreement_required`), ask for it:

```python
if not await app.require_agreement("uploaded_images"):
    return  # the member declined: do not upload
```

It reads the member's status (`terms.status`), shows the terms in a dialog when the current
version was not agreed to, and records the agreement. In a headless client it raises
`tgzr.edge.nice_client.terms.AgreementRequired`. Org admins add terms; `uploaded_images` is built in.
