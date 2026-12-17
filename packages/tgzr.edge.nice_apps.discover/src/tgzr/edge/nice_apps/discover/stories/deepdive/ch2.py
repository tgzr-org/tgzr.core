"""Chapter 2 of the Tech Deep Dive: The client.

Inside one org's client (``tgzr.edge.nice_client``): NiceApps and their handlers, the shell, the
client API and refused plugins, widgets and the home screen, themes and branding, the current
context, settings inherited down the entity tree, user documents, and the Manage app.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, code, concept, diagram, points, split

# -- 1. the chapter ---------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        2,
        "The client",
        "One org's window: a shell around apps that Python packages bring.",
        [
            "NiceApps",
            "the shell",
            "client API 3.2",
            "widgets",
            "the home screen",
            "themes and branding",
            "the context",
            "settings",
            "user documents",
            "the Manage app",
        ],
    )


DIVIDER_NOTES = """
Chapter 1 ended with one client process per org. This chapter opens one.

The client, `tgzr.edge.nice_client`, is a **NiceGUI** application serving one org to one member.
It has almost no features of its own: what the member sees comes from **NiceApps**, Python
packages found through an entry point, which the org deploys or the member installs from the hub.

- **NiceApps** and their handlers: pages, header items, the header menu, the right drawer panel,
  widgets, lifecycle handlers; the **shell** that frames them.
- The **client API** version, and what happens to an app that does not fit.
- **Widgets** and the **home screen** built from them.
- **Themes and branding** from `tgzr.libs.nice`.
- The **current context**, an entity of the org, and the **settings** inherited down the entity
  tree (V3-D49).
- **User documents**, an app's per-user data synced by the org (D62).
- The builtin **Manage** app: updates, plugins, attention, actions, context pages.

Code on these slides is the real API; the `tgzr-nice-app` and `tgzr-nice-ui` skills, shipped with
the packages, carry the full reference.
"""

# -- 2. the map -------------------------------------------------------------------------------


def client_map(s: SlideContext) -> None:
    s.title("Inside an org client")
    w, h = 360, 110
    nodes = [
        Node(
            "client",
            "Org client",
            780,
            470,
            360,
            130,
            icon="app",
            sub="tgzr.edge.nice_client",
            info="One NiceGUI process per member and org, started by the agent in the org's UI "
            "environment. It loads the apps installed there and frames them in its shell.",
            accent=True,
        ),
        Node(
            "shell",
            "Shell",
            180,
            240,
            w,
            h,
            icon="window",
            sub="header, drawers",
            info="The header (org, app switcher, header items, menu, avatar), the left drawer (the shown "
            "app's pages) and the right drawer (one tab per app panel).",
        ),
        Node(
            "builtin",
            "Builtin apps",
            780,
            240,
            w,
            h,
            icon="gift",
            sub="apps, manage",
            info="The client's own: `apps` (the default launcher, a card per app) and `manage` (its "
            "pages: updates, plugins, context, environments, access...). Their names are reserved.",
        ),
        Node(
            "apps",
            "NiceApps",
            1380,
            240,
            w,
            h,
            icon="puzzle",
            sub="entry points",
            info="Packages with an entry point in tgzr.edge.nice_client.plugins: deployed by the org "
            "(edge_requirements) or added by the member from the hub.",
        ),
        Node(
            "docs",
            "User documents",
            180,
            480,
            w,
            h,
            icon="folder",
            sub="per user, synced",
            info="What an app keeps for its user: JSON files in the home, synced with the org's "
            "user_documents module, pushed live (D62).",
            step=2,
        ),
        Node(
            "context",
            "Current context",
            1380,
            480,
            w,
            h,
            icon="tree",
            sub="EntityRef",
            info="The entity the member works on (a project, a shot, a task), shared by every app; "
            "settings are read for it.",
            step=2,
        ),
        Node(
            "nice",
            "tgzr.libs.nice",
            180,
            720,
            w,
            h,
            icon="brush",
            sub="themes, branding, forms",
            info="The NiceGUI toolkit: themes, branding, pydantic forms, remote UI documents, sortable lists.",
            step=3,
        ),
        Node(
            "session",
            "OrgSession",
            780,
            740,
            w,
            h,
            icon="server",
            sub="commands, queries, SSE",
            info="app.context.session: calls the org as the member, with tokens from the agent's "
            "broker; one event stream per client serves every app.",
            step=3,
        ),
        Node(
            "host",
            "Agent and Host",
            1380,
            720,
            w,
            h,
            icon="laptop",
            sub="runs, window",
            info="app.context.agent runs processes in an entity's environment; the Host service talks "
            "to the window: notifications, rail badge, file pickers, links.",
            step=3,
        ),
    ]
    edges = [
        Edge("client", "shell", "frames"),
        Edge("client", "builtin", "loads"),
        Edge("client", "apps", "loads"),
        Edge("client", "docs", "syncs", step=2),
        Edge("client", "context", "keeps", step=2),
        Edge("client", "nice", "uses", step=3),
        Edge("client", "session", "the org", step=3),
        Edge("client", "host", "the computer", step=3),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 945, 1600, size=22, align="center", classes="opacity-60", step=3)


MAP_NOTES = """
The client in three rings, one per step.

1. **What frames and fills the window.** The **shell** (header, left and right drawers, toggle
   icons) frames the **shown app**. Apps are the two **builtin** ones (`apps`, the default
   launcher, and `manage`, the client's own pages) and the **NiceApps** found through the entry
   point group `tgzr.edge.nice_client.plugins`.
2. **What the client keeps for the member.** **User documents**, small JSON documents per app and
   user, synced with the org; and the **current context**, the entity of the org the member picked,
   which every app reads.
3. **What it talks to.** `tgzr.libs.nice` gives the elements (themes, branding, pydantic forms,
   remote UI); `app.context.session` is the `OrgSession` calling the org as the member (commands,
   queries, one event stream for every app, V3-D45); `app.context.agent` and the **Host** service
   reach the computer: runs in an entity's environment, notifications, the rail's badge, file
   pickers.

All of this is **client API 3** (V3-D23), version 3.2 today: what an app may use, and what the
client checks before loading it.
"""

# -- 3. NiceApps ------------------------------------------------------------------------------


def nice_apps(s: SlideContext) -> None:
    concept(
        s,
        "NiceApps",
        subtitle="An app is a Python package the client discovers",
        used=[
            "Apps in the switcher, on the home screen, in Manage",
            "The org deploys apps through a module's `edge_requirements`",
            "Members add their own from the hub",
            "A broken app is refused, never the client: Manage > Plugins",
        ],
        built=[
            "Entry point group `tgzr.edge.nice_client.plugins`",
            "An `AppPlugin` whose `get_app()` gives a `NiceApp`",
            "Refused: `get_app()` fails, `client_api` excludes 3.2...",
            "...a reserved name (`apps`, `manage`), a failing `@setup`",
            "One process per member and org: module state is per user",
        ],
        dev=[
            "`@app.page(path, title=)`: a page of the app",
            "`@app.header`, `@app.header_menu`, `@app.right_panel`",
            "`@app.setup`, `@app.startup`, `@app.connect`",
            "`@app.on_org_events(...)`: the org's live events",
            "`app.context.session`: the org, as the member",
        ],
    )


NICEAPPS_NOTES = """
**How it is used.** Members see apps: in the header's app switcher, as cards or shortcuts on the
launcher, on Manage's Plugins page. An **org deploys** apps: a module's `edge_requirements`
returns the packages for the asking client, and they land in the org's UI lock (V3-D22). A
**member adds** apps from the hub, as an overlay on that lock.

**How it is built.** An app plugin is an installed package with an entry point in
`tgzr.edge.nice_client.plugins`, giving an `AppPlugin` subclass (built without arguments) whose
`get_app()` returns a `NiceApp`. Loading goes through `tgzr.libs.plugins.PluginManager`. The client
**refuses** a plugin, with the reason on Manage's Plugins page, when `get_app()` fails, when the
client's API version is outside the app's `client_api`, when its name is `apps` or `manage`, when
a `@setup` handler raises, or when a service it requires cannot be given. A refused plugin never
stops the client.

**For developers.** Handlers take no context argument: they read `app.context`.
`@app.setup` (once, before the client is ready; raising refuses the app), `@app.startup` (once per
process), `@app.connect` (each window or tab), `@app.page`, `@app.header` (on every page, whichever
app is shown), `@app.header_menu` (the ⋮ menu of the shown app), `@app.right_panel` (a tab in the
right drawer), `@app.on_org_events(*stream_types)` (the org's new events the member may read, one
SSE connection per client, V3-D45). Apps can also offer typed services to each other
(`app.provide`, `app.require`, D65 and V3-D48).
"""

# -- 4. a minimal NiceApp ---------------------------------------------------------------------

MINIMAL_APP = """
from nicegui import ui
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

app = NiceApp("notes", title="Notes", client_api=">=3,<4")


class NotesPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app


@app.page("/", title="Notes")
def index() -> None:
    ui.label("Hello from Notes")
"""

MINIMAL_TOML = """
[project.entry-points."tgzr.edge.nice_client.plugins"]
notes = "acme_notes:NotesPlugin"
"""


def minimal_app(s: SlideContext) -> None:
    s.title("A minimal NiceApp")
    points(
        s,
        [
            "No dependency on the client or NiceGUI: the org's UI environment has them",
            "`client_api`: the client API versions the app supports (the client is at **3.2**)",
            "The plugin class is built without arguments",
            "A page with a `title` and no path parameter is listed in the left drawer",
            'Its URL: `app.url("/")` gives `/apps/notes`',
        ],
        x=160,
        y=230,
        w=620,
        size=27,
    )
    code(s, MINIMAL_APP, 820, 230, 940, caption="acme_notes/__init__.py", step=2, size=20)
    code(s, MINIMAL_TOML, 820, 790, 940, lang="toml", caption="pyproject.toml", step=3, size=20)


MINIMAL_NOTES = """
The smallest app the client accepts: one module and one entry point.

- **`NiceApp(name, ...)`**: the name is in its URLs and widget ids (lowercase letters, digits,
  `_` or `-`). `title`, `description` and `icon` (a Material icon name) are what members see.
  `client_api` is a version range: `">=3,<4"` accepts every client API 3; an app using settings
  declares `">=3.1,<4"`, one using actions `">=3.2,<4"`.
- **`AppPlugin`**: the entry point's target, built without arguments; `get_app()` returns the app.
- **`@app.page("/", title="Notes")`**: a page at `/apps/notes`; pages may be sync or async, and
  take path parameters (`/items/{item_id}`). Titled pages without parameters fill the left drawer
  while the app is shown.

The package's `dependencies` do **not** name `tgzr.edge.nice_client` or `nicegui`: the client's
environment provides them, and the org's resolution must never pick a client version for an app.
Add only what the app needs beyond the client (`tgzr.libs.nice` for its elements, a module's
contract package to call it typed).

To test: `load_plugins([EntryPoint(...)])` checks the client accepts it, and `NiceAppManager` with
NiceGUI's `User` simulation drives its pages. The reference app to copy is
`tgzr.edge.nice_apps.example`, a notes app using every kind of handler.
"""

# -- 5. the shell -----------------------------------------------------------------------------

SHELL_CODE = """
app = NiceApp("board", layout=ShellLayout(
    left_drawer=Panel(open=False),  # hidden at first, its toggle kept
))
"""


def shell(s: SlideContext) -> None:
    s.title("The shell around every app")
    nodes = [
        Node(
            "header",
            "Header",
            260,
            220,
            1400,
            120,
            sub="org · back, home, app switcher · @header items · ⋮ · avatar",
            info="The org name and the shown app; back, home and the app switcher (Home, then the apps "
            "visited); every app's @header items; the shown app's @header_menu; the member's card with "
            "Sign out. It wraps and grows when the items do not fit.",
        ),
        Node(
            "left",
            "Left drawer",
            260,
            380,
            320,
            400,
            sub="titled pages",
            info="The shown app's pages that have a title and no path parameter. Resizable from 160 to 640 px.",
        ),
        Node(
            "page",
            "Page",
            620,
            380,
            680,
            400,
            sub="/apps/<name>/...",
            info="The shown app's page. Size it from q-page, never from a fixed header height. "
            "app.context.set_presenting(True) hides the shell for a full-page view.",
            accent=True,
        ),
        Node(
            "right",
            "Right drawer",
            1340,
            380,
            320,
            400,
            sub="@right_panel tabs",
            info="Vertical tabs, one per app with a @right_panel, re-rendered on every page with the "
            "shown app and path.",
        ),
    ]
    diagram(s, nodes)
    code(s, SHELL_CODE, 260, 820, 1400, caption="per app: what is open when it is first shown", step=2, size=20)


SHELL_NOTES = """
**How it is used.** Every page belongs to an app, and the shell frames the **shown app**:

- **Header**: the org name and the app's title; back, home (`/`) and an **app switcher** (Home,
  then the apps visited since the client started); every app's `@header` items (the context chip,
  the theme button, an update tag); the shown app's `@header_menu` (⋮); the member's avatar and
  card (name, roles, **Sign out**).
- **Left drawer**: the shown app's titled pages. **Right drawer**: one vertical tab per app with a
  `@right_panel`. Both are resizable (160 to 640 px).
- Three **toggle icons** show or hide the left drawer, the header and the right drawer.

**How it is built.** The client (`tgzr.edge.nice_client.ui`) is a NiceGUI single-page application:
one root page builds the shell, and `ui.sub_pages` routes `/apps/<name>/...` to the apps. `/` shows
the **launcher app**'s main page: the builtin `apps` until an app calls
`app.context.shell.set_launcher_app(name)` (the home screen does). A second launcher raises
`LauncherConflict`.

**For developers.** `layout=ShellLayout(header=, left_drawer=, right_drawer=)` with `Panel(open=,
toggle=)` sets, per app, what is open when the app is first shown and which toggles are visible;
the member's changes are kept per app while the client runs. `app.context.set_presenting(True)`
hides the whole shell for a slide show (this deck uses it) or a full-page view: use it rather than
CSS.
"""

# -- 6. widgets and the home screen -----------------------------------------------------------


def widgets(s: SlideContext) -> None:
    concept(
        s,
        "Widgets and the home screen",
        subtitle="A piece of one app, shown inside another",
        used=[
            "The home screen: a dock and screens of widgets",
            "Edit: right click on free space, or ⋮ > Edit home screen",
            "Add, move, resize widgets; edit their options in a form",
            "The layout follows the member to their other machines",
            "Without the home screen, `/` lists the apps",
        ],
        built=[
            "A widget's id: `widget:<app>:<name>`",
            "Metadata: title, icon, description, size, an options model",
            "Options are validated; every field has a default",
            "The home screen makes itself the launcher (`/`)",
            "Its layout: the user document `home_screens`",
        ],
        dev=[
            "`@app.widget(name, title=, size=(2, 1), options=Model)`",
            "Fill the tile: `w-full h-full`, text in container units",
            "`app.render_widget(id)`: embed another app's widget",
            "`app.has_widget(id)`, or catch `WidgetNotFound`",
            "`all_widgets()` of `app.context.manager` lists them",
        ],
    )


WIDGETS_NOTES = """
**How it is used.** The **home screen** (`tgzr.edge.nice_apps.home_screen`) is the client's `/`
when it is installed: a **dock** at the top and **screens** of widgets, switched with dots, swipes
or the arrow keys. In edit mode (a right click on free space, or ⋮ > Edit home screen), free cells
show **+**, widgets are dragged, resized within their limits, moved to another screen, and their
options edited in a form generated from the widget's model. The layout is a user document, so it
follows the member to their other machines. Without the home screen, `/` shows the builtin `apps`
launcher.

**How it is built.** A widget is a renderer an app declares with `@app.widget`; other apps embed it
by id, `widget:<app>:<name>`. Its metadata (`title`, `icon`, `description`, `size` and
`min_size`/`max_size` in grid cells, and an `options` pydantic model whose fields all have
defaults) lets the home screen list, place and configure it. The client validates the options:
`WidgetOptionsInvalid` when they do not fit. The home screen calls `set_launcher_app` in its
startup and keeps its layout in the `home_screens` document. Its own widgets: app shortcuts, a
clock, help, settings, and a **Context** widget.

**For developers.** A widget must fill the element it is built in (`w-full h-full`): a tile can
have any span, and the widget is never told its pixel size. To fit text, make the root a CSS size
container (`container-type: size`) and size the text in `cqw`/`cqh` units. The Manage app's
`widget:manage:theme_selector` and `widget:manage:update_tag` are widgets too.
"""

# -- 7. a widget ------------------------------------------------------------------------------

WIDGET_CODE = """
from nicegui import ui
from pydantic import BaseModel, Field


class CountOptions(BaseModel):  # every field has a default
    limit: int = Field(default=5, ge=1, le=50)


@app.widget("open_count", title="Open tickets", icon="list",
            size=(2, 1), options=CountOptions)
def open_count(options: CountOptions) -> None:
    root = ui.column().classes("w-full h-full items-center")
    root.style("container-type: size; justify-content: center")
    with root:
        ui.label("12").style("font-size: min(20cqw, 70cqh)")
"""

EMBED_CODE = """
# in any other app's page
app.render_widget("widget:tickets:open_count", limit=3)
"""


def widget_code(s: SlideContext) -> None:
    s.title("A widget")
    points(
        s,
        [
            "Declared at module level, sync only",
            "Called with the validated options model",
            "Fills its tile; text sized in container units",
            "The home screen edits `CountOptions` in a form",
            "Other apps embed it by its id",
        ],
        x=160,
        y=230,
        w=560,
        size=27,
    )
    code(s, WIDGET_CODE, 760, 230, 1000, caption="tickets app: a widget", step=2, size=20)
    code(s, EMBED_CODE, 760, 810, 1000, caption="embedding it", step=3, size=20)


WIDGET_CODE_NOTES = """
A widget for a hypothetical tickets app, the way the `tgzr-nice-app` skill writes it.

- **`@app.widget(name, ...)`** registers a renderer under `widget:tickets:open_count`. Widget
  handlers are **sync only**. `size=(2, 1)` places it on two columns and one row of the home
  screen's grid; `min_size` and `max_size` bound the member's resizing.
- **`options=CountOptions`**: the widget is called with **one argument**, the validated model.
  `render_widget` keyword arguments are validated against it (`WidgetOptionsInvalid` otherwise),
  and the home screen edits it with a form generated from the model (`Field` bounds and
  descriptions show there). Every field needs a default: a widget is added before anyone edits it.
  A widget without `options` is called with the keyword arguments as they come.
- **Filling the tile.** The root takes the whole tile (`w-full h-full`) and becomes a CSS size
  container; the label's `font-size` in `cqw`/`cqh` follows every resize in the browser, with no
  server round trip. A widget is never told its span or pixel size.

Embedding: `app.render_widget(id, **options)` renders another app's widget in the current element,
or raises `WidgetNotFound` when that app is not installed; `app.has_widget(id)` checks first.
`app.widget_info(id)` and `app.context.manager.all_widgets()` give the metadata.
"""

# -- 8. themes and branding -------------------------------------------------------------------


def themes(s: SlideContext) -> None:
    concept(
        s,
        "Themes and branding",
        subtitle="The member's theme, the studio's logo",
        used=[
            "The palette button in the header: theme and mode",
            "Dark by default; light or auto",
            "Manage > Themes: edit and duplicate themes",
            "The choice follows the member: the `manage/theme` document",
            "A studio's logo and favicon come from its branding",
        ],
        built=[
            "`tgzr.libs.nice`: `ThemeManager`, `ThemeSwitcher`, `ThemeEditor`",
            "Packages add themes: `tgzr.libs.nice.themes` (V3-D41)",
            "Brandings: entry points `tgzr.libs.nice.branding` (D67)",
            "`get_branding()`: the highest `branding_weight`, else TGZR",
            "A tie never stops the client: first by name, a warning",
            "`default_theme`: the theme new members start with",
        ],
        dev=[
            "Never call `ui.dark_mode` or `ui.colors` in an app",
            'Theme colors only: `color="primary"`, `text-negative`',
            "`rounded-borders` follows the theme's radius",
            "Export a theme from Manage, ship it with `load_theme`",
            "See the example branding package, MyStudio",
        ],
    )


THEMES_NOTES = """
**How it is used.** The member picks a **theme** and a **mode** (dark by default, light or auto)
with the palette button in the header, and edits their own themes on Manage's Themes page (built-in
and package themes are read-only: duplicate one to change it). The choice is the `manage/theme`
user document, so it follows the member to their other machines. The **branding** is the
installed look: the logo and the favicon, TGZR's unless the org deploys a branding package.

**How it is built.** `tgzr.libs.nice.tools.themes` holds `ThemeManager` (the themes and the
member's config, applied on every page by the client), `ThemeSwitcher` and `ThemeEditor`.
**Packages add themes** through the entry point group `tgzr.libs.nice.themes`: a `Theme`, a list,
or a callable (V3-D41); names are unique, a member's own theme is never lost to an install.
**Brandings** subclass `tgzr.libs.nice.branding.Branding` and declare an entry point in
`tgzr.libs.nice.branding`; `get_branding()` picks the highest `branding_weight`, else
`TGZRBranding`. A tie uses the first by entry point name and logs a warning: the look never costs
the member their client (V3-D44). `Branding.default_theme` names the theme new members start with.

**For developers.** In an app, never apply themes yourself (`ui.dark_mode`, `ui.colors`, a
`ThemeManager`, a branding's `apply()`): the client does. Style with the theme's colors
(`color="primary"`, `text-negative`, `bg-info`, `opacity-60`), never fixed ones. The example
branding, MyStudio, ships its logo, favicon and a theme exported from the Themes page.
"""

# -- 9. the current context -------------------------------------------------------------------


def context(s: SlideContext) -> None:
    concept(
        s,
        "The current context",
        subtitle="The entity the member works on, shared by every app",
        used=[
            "Pick a project, a shot, a task: only those you may view",
            "Manage > Context, or the Entity Browser's **Make current**",
            "A context chip in the header opens the Entity Browser",
            "Kept for the member: the `manage/context` user document",
            "A link: `tgzr://<host>/context/<id>?run=blender`",
        ],
        built=[
            "`EntityRef(id, type, code, path, name)`: one class (V3-D51)",
            "The same in NiceApps, DCC plugins and scripts",
            '`path`: the codes joined by " / ", root first',
            "Entity Browser: `entities.children`, `search`, `path`",
            "Its action contexts: `detail_pane`, `entity_menu`",
        ],
        dev=[
            "`app.context.entity`: an `EntityRef`, or None",
            "`@app.on_context_change`: outside any page",
            "`EntityRef.from_row(row, path)`, `to_json`, `from_json`",
            '`app.context.agent.run(entity, "python", argv)`',
            "The chip in any app: `widget:entity_browser:context`",
        ],
    )


CONTEXT_NOTES = """
**How it is used.** The member picks a **context**: an entity of the org's tree (a project, an
episode, a shot, a task), among those they may view. They pick it on Manage's Context page (browse
the levels, or search), or in the **Entity Browser** (`tgzr.edge.nice_apps.entity_browser`, from
the hub: the org's entities in columns, the selected one's details, **Make current**). The
Entity Browser can show the context as a chip in the header. A `tgzr://<host>/context/<entity
id>` link sets it from outside, `?run=blender` also starts Blender in it.

**How it is built.** The context is an `EntityRef`, a frozen dataclass in
`tgzr.orgs.contract.builtins.entities` (V3-D51), re-exported by `tgzr.edge.nice_client.context`
and the DCC runtime: **the same class** in NiceApps, DCC plugins and scripts, so a studio library
takes one from any of them. It is kept in the `manage/context` user document, so it follows the
member. The Entity Browser reads the org with `entities.children`, `entities.search` and
`entities.path`, which only answer with what the member may see, and offers two action contexts
(`entity_browser.detail_pane`, `entity_browser.entity_menu`) where other packages add actions
(V3-D58).

**For developers.** `app.context.entity` is the current `EntityRef` or `None`;
`@app.on_context_change` handlers run in the event loop, outside any page: note the change and let
pages follow. `app.context.agent.run(entity, "python", argv)` starts a process in the entity's
environment; `agent.context(entity, profile)` gives the org's answer (lock hash, explain).
"""

# -- 10. context and settings in code ---------------------------------------------------------

CONTEXT_CODE = """
from nicegui import run, ui
from tgzr.edge.nice_client.context import EntityRef
from tgzr.orgs.modules.entity_settings_example import contract


@app.on_context_change
def changed(entity: EntityRef | None) -> None:
    state.revision += 1  # open pages follow it


@app.page("/", title="Here")
async def here() -> None:
    entity = app.context.entity  # None: the org root
    ui.label(entity.label if entity else "Pick a context")
    look = await run.io_bound(app.context.settings, contract.look)
    ui.label(f"Color here: {look.color}")
"""


def context_code(s: SlideContext) -> None:
    split(
        s,
        "The context and its settings, in code",
        [
            "**Settings** (V3-D49): keys org modules declare, set on any entity",
            "Each field: the closest level wins, from the org root down",
            "`app.context.settings(key)`: the context's values, typed",
            "Cached until a `settings.Value` event; blocking on a miss",
            "Guard the page: `await app.modules_available([...])`",
            "Not for per-user choices: those are user documents",
        ],
        CONTEXT_CODE,
        caption="an app reading the context and a settings key",
        size=26,
        left_w=640,
    )


CONTEXT_CODE_NOTES = """
**The context.** `app.context.entity` gives the current `EntityRef` (`id`, `type`, `code`, `path`,
`name`; `label` is the path, else the code, else the id), or `None`. `@app.on_context_change`
runs outside any page, so it only notes the change; open pages follow with a binding or a timer.

**Settings** (V3-D49, client API 3.1: declare `client_api=">=3.1,<4"`). An org module declares
**settings keys** (`Module(settings=[SettingsKey(...)])`), each a pydantic model whose fields all
have defaults; its contract exposes a typed handle, here `contract.look`, a
`SettingsKeyRef[EntityLook]` (a color and a tag list). Values can be set on the org root and on any
entity; the org **folds** them per top-level field: the model's defaults, then the root, each
ancestor from the root down, then the entity; the closest level wins. Lists are replaced, not
merged.

`app.context.settings(ref)` returns the folded values for the current context (the org root's
without one) as the key's model. It is cached per entity and key until a `settings.Value` event
arrives, and **blocks** on a cache miss: call it through `run.io_bound` in async handlers. Settings
need their module on the org: guard pages with `await app.modules_available([...])`.
`session.settings_explain(ref, entity_id)` also says where each field comes from.

The worked example is the pair `tgzr.orgs.modules.entity_settings_example` and
`tgzr.edge.nice_apps.entity_settings_example` ("Set here", "Reset to inherited"). Not built yet: an
editor for settings in the client's Manage app (the org's admin UI has one).
"""

# -- 11. user documents -----------------------------------------------------------------------

DOCUMENT_CODE = """
from pydantic import BaseModel, Field
from tgzr.edge.nice_client.user_documents import DocumentInvalid


class Prefs(BaseModel):  # every field has a default
    page_size: int = Field(default=20, ge=1, le=200)


prefs = app.document("prefs", Prefs)  # at module level


def current() -> Prefs:
    try:
        return prefs.load()  # a local file: fast, offline
    except DocumentInvalid:  # damaged, or another version's
        return Prefs()
"""


def user_documents(s: SlideContext) -> None:
    split(
        s,
        "User documents",
        [
            "What an app keeps for its user: settings, a layout, recent items",
            "Local first: JSON in `orgs/<org>/apps/<app>/documents`",
            "Synced with the org, pushed live to the other machines",
            "Changed on both sides: the org wins (D62)",
            "Only what differs from the defaults is stored; 64 KiB at most",
            "Personal data: encrypted in the org's log, erased with the member",
        ],
        DOCUMENT_CODE,
        caption="prefs.save(Prefs(page_size=50)), prefs.delete(), @prefs.on_change",
        size=26,
        left_w=640,
    )


DOCUMENTS_NOTES = """
**How it is used.** Whatever an app keeps **for its user** (its settings, a layout, recent items)
goes in user documents. The member changes them on one machine and finds them on the others: the
home screen's layout, the theme, the context and the Entity Browser's options are user documents.

**How it is built** (D62, live push since V3). A document is a named pydantic model per app,
stored as a JSON file in `<home>/orgs/<org>/apps/<app>/documents/<name>.json`. `load`, `save` and
`delete` only touch that file: fast, offline, never raising for the org. The client **syncs** at
start once signed in and about two seconds after a local change, with the org's builtin
`user_documents` module, which identifies a document by (member, app, name) and counts its
revisions. Changes from other machines arrive live over the client's event stream; `on_change`
handlers then run. Changed on both sides: **the org's version wins** and the local change is
dropped. Only the fields that differ from the defaults are stored, so a new default applies to
everyone who never set it. A document is 64 KiB at most; it is the member's **personal data**:
encrypted in the org's log, erased with the member.

**For developers.** Declare documents at module level with `app.document(name, Model)`.
`DocumentInvalid` (from `load` and `exists`) is never hidden: fall back to the defaults or offer
"Revert to default" (`delete()`). Add fields with defaults; renaming or retyping a field makes
older documents invalid. `PydanticForm(prefs.load(), on_submit=prefs.save)` from `tgzr.libs.nice`
edits one. Not for data shared between members (an org module's job) nor for files.
"""

# -- 12. the Manage app -----------------------------------------------------------------------


def manage(s: SlideContext) -> None:
    concept(
        s,
        "The Manage app",
        subtitle="The client's own pages, at /apps/manage",
        used=[
            "Updates: the org's UI environment against the running one",
            "Packages: the member's own; Plugins: loaded and refused",
            "Attention: what the org's badge counts, per module",
            "Actions: switch off other packages' actions (V3-D58)",
            "Context, Environments, Access: the current entity",
            "Modules: the org's modules, their pages, a form per call",
        ],
        built=[
            "A builtin app, `manage`, built by the client itself",
            "Provides the `Host` and `PackageInstaller` services",
            "Its documents: `context`, `theme`, `preferences`, `packages`...",
            "Module pages: remote UI documents, `RemoteRenderer`",
            "Header widgets: the update tag, the theme selector",
        ],
        dev=[
            "`/apps/manage/plugins` says why a plugin was refused",
            "`/apps/manage/actions`: each action's errors, counted",
            "It offers the action context `manage.context`",
            "`app.require(PackageInstaller)`: install a package",
            "`Host`: `notify`, `set_badge`, `open`, `pick_files`",
        ],
    )


MANAGE_NOTES = """
**How it is used.** Manage holds the client's own pages: **Overview** (the org, who the member is
there, its modules), **Context** (pick the current entity; DCC actions such as "Open in Blender"),
**Attention** (what each module counts on the org's badge), **Modules** (each module's commands,
queries and pages, allowed or not, and a form to run any of them), **Environments** (the
context's environment specs, locks and `explain`), **Access** (who has access to the current
entity), **Plugins** (loaded apps, refused plugins with their reason, services), **Actions**
(switch actions off, see their errors), **Packages** (the member's own), **Updates** (the org's UI
environment against the running one, and Restart), **Settings** and **Themes**.

**How it is built.** `manage` is a builtin NiceApp the client builds itself (its name is
reserved). It provides two services at default priority: `Host` (the window: notifications, the
rail's badge, links, file pickers) and `PackageInstaller` (one call adds or removes a package and
builds the next environment). It keeps the `context`, `theme`, `preferences`, `packages` and `actions`
user documents. Module pages are remote UI documents served by the org and drawn by
`tgzr.libs.nice`'s `RemoteRenderer`; query and command forms are built from the org's JSON Schemas.
Its header shows the update tag and the theme selector, both widgets.

**For developers.** When an app does not show, read `/apps/manage/plugins` first. Actions
contributed to `manage.context` appear on the Context page. Apps require `Host` and
`PackageInstaller` like any service; the hub is built on `PackageInstaller`.
"""

SLIDES = [
    Slide(title="Chapter 2: The client", render=divider, steps=2, notes=DIVIDER_NOTES),
    Slide(title="Inside an org client", render=client_map, steps=3, notes=MAP_NOTES),
    Slide(title="NiceApps", render=nice_apps, steps=3, notes=NICEAPPS_NOTES),
    Slide(title="A minimal NiceApp", render=minimal_app, steps=3, notes=MINIMAL_NOTES),
    Slide(title="The shell", render=shell, steps=2, notes=SHELL_NOTES),
    Slide(title="Widgets and the home screen", render=widgets, steps=3, notes=WIDGETS_NOTES),
    Slide(title="A widget", render=widget_code, steps=3, notes=WIDGET_CODE_NOTES),
    Slide(title="Themes and branding", render=themes, steps=3, notes=THEMES_NOTES),
    Slide(title="The current context", render=context, steps=3, notes=CONTEXT_NOTES),
    Slide(title="The context and its settings, in code", render=context_code, steps=2, notes=CONTEXT_CODE_NOTES),
    Slide(title="User documents", render=user_documents, steps=2, notes=DOCUMENTS_NOTES),
    Slide(title="The Manage app", render=manage, steps=3, notes=MANAGE_NOTES),
]
