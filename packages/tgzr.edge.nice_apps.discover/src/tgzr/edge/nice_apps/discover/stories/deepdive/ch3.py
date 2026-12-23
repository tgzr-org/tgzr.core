"""Chapter 3 of the Tech Deep Dive: the hub.

The client-only store (D70): how it reads package indexes into a catalog, the hub data a
publisher ships, the kinds it lists, the store page, installing as an overlay lock, updates,
trusted publishers, and the ``hub-data`` commands.
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, code, concept, diagram, points, split

# -- 1. divider ----------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        3,
        "The hub",
        "Where users find apps, looks and extensions, read from ordinary package indexes.",
        ["catalog", "hub data", "kinds", "store page", "installing", "updates", "trusted publishers", "hub-data"],
    )


DIVIDER_NOTES = """
The hub is the TGZR desktop's store: an app (`tgzr.edge.nice_apps.hub`) inside each org client
that lists what the org's package indexes offer and installs some of it for the signed-in user.

This chapter follows a package from the publisher to the user's next client:

- how the hub **reads package indexes** into a catalog cached on disk;
- what a publisher writes in **`tgzr_hub_data.toml`**, and what falls back to the package metadata;
- the **kinds** it lists: apps, looks and extensions are installed; org modules and reactors are
  only advertised;
- the **store page**: what an app needs from the org, its services and its actions;
- **installing**: the user's packages are an overlay lock on the org's UI lock, applied at the
  next restart; **updates** only on request;
- **trusted publishers**, on the org side and on the desktop;
- the publisher's side: `tgzr.tools.devops hub-data init`, `sync` and `check`.

Decisions: D70 (the hub, client-only), V3-D22 (the UI environment is a lock), V3-D40 to V3-D43,
V3-D59 (extensions).
"""

# -- 2. map --------------------------------------------------------------------------------


def hub_map(s: SlideContext) -> None:
    s.title("The hub, end to end")
    w, h = 260, 110
    nodes = [
        Node(
            "publisher",
            "Publisher",
            170,
            560,
            w,
            h,
            icon="code",
            sub="hub-data sync",
            info="Builds a wheel with a `tgzr_hub_data.toml` next to its `__init__.py` (title, tagline, icon, "
            "screenshots, services, actions...) and uploads it to a package index.",
        ),
        Node(
            "indexes",
            "Package indexes",
            170,
            240,
            w,
            h,
            icon="cube",
            sub="PEP 503 / 691",
            info="Standard simple-API indexes: TGZR's beta index, a studio's devpi or registry. The hub reads the "
            "ones the client installs from, in priority order: the org's, then the client's.",
        ),
        Node(
            "catalog",
            "Catalog",
            620,
            240,
            w,
            h,
            icon="folder",
            sub="cache/hub",
            info="`tgzr.libs.package_management.catalog.Catalog`: per index, its projects and the entry of each "
            "newest wheel, kept under the wheel's sha256. A wheel is downloaded and read once; no code runs.",
        ),
        Node(
            "hub",
            "Hub pages",
            1070,
            240,
            w,
            h,
            icon="window",
            sub="Discover, store page",
            info="Discover (featured, topics, new and updated, everything), topic, publisher and source pages, a "
            "store page per product, Installed, Preferences; two widgets: New apps and App updates.",
        ),
        Node(
            "org",
            "The org",
            1500,
            240,
            w,
            h,
            icon="server",
            sub="modules, access",
            step=2,
            info="The hub asks the org which modules it has (module versions, `/info`) and whether the user holds "
            "each permission an app needs (`access.check` on `org:self`). It also gives the indexes and the UI lock.",
        ),
        Node(
            "installer",
            "Installer",
            1070,
            560,
            w,
            h,
            icon="download",
            sub="Manage service",
            step=2,
            info="A service the builtin Manage app provides (`tgzr.edge.nice_client.installer`): `install(name)` "
            "or `remove(name)`, one call; nothing changes when it fails.",
        ),
        Node(
            "agent",
            "Local agent",
            620,
            560,
            w,
            h,
            icon="laptop",
            sub="overlay lock",
            step=3,
            info="Resolves the org's UI lock plus the user's packages (the org lock as constraints) into an "
            "overlay lock, and builds that environment by its hash (`POST /clients/overlay`).",
        ),
        Node(
            "client",
            "Next client",
            620,
            820,
            w,
            h,
            icon="app",
            sub="restarted",
            step=3,
            info="The user presses Restart: the agent restarts the org client in the new environment "
            "(`POST /clients/restart`). The app is there.",
        ),
    ]
    edges = [
        _edge("publisher", "indexes", "wheel"),
        _edge("indexes", "catalog", "wheels"),
        _edge("catalog", "hub", "entries"),
        _edge("hub", "org", "asks", step=2, dashed=True),
        _edge("hub", "installer", "install", step=2),
        _edge("org", "installer", "indexes, lock", step=2, dashed=True),
        _edge("installer", "agent", "overlay", step=3),
        _edge("agent", "client", "restart", step=3),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 950, 1600, size=22, align="center", classes="opacity-60", step=3)


def _edge(a: str, b: str, label: str = "", *, step: int = 1, dashed: bool = False) -> Edge:
    return Edge(a, b, label, step=step, dashed=dashed)


MAP_NOTES = """
The whole path of a product, from the publisher to the user's client.

1. **Publish.** A publisher builds an ordinary wheel. Next to the package's `__init__.py` it ships
   `tgzr_hub_data.toml` and its images; `tgzr.tools.devops hub-data sync` wrote the services and
   actions into it from the code. The wheel goes to any package index.
2. **Read.** The hub runs in the org client. Its `IndexSource` reads the indexes the client installs
   from (the org's first) into a `Catalog` on disk, in a background thread, at most every 15 minutes
   (`REFRESH_EVERY`). Pages show the cached catalog at once, offline too.
3. **Ask the org.** A store page asks the org what the app needs: which modules it has and whether
   the user holds the permissions the app names. This is information only, nothing is blocked.
4. **Install.** Get calls the `PackageInstaller` service of the Manage app. The agent resolves the
   org's UI lock plus the user's packages into an **overlay lock** and builds it.
5. **Restart.** The next client runs in that environment, with the new app.

The hub never imports a package and never runs publisher code: everything it shows comes from the
wheel's metadata and its hub data.
"""

# -- 3. client-only store ------------------------------------------------------------------


def store(s: SlideContext) -> None:
    concept(
        s,
        "A client-only store",
        subtitle="D70: an app in the client, no server of its own",
        used=[
            "**Discover**: featured, topics, new and updated, everything",
            "Browse **by publisher** and **by source** index",
            "A **type filter**: apps, look and feel, extensions, modules...",
            "**Installed**: your apps, those provided for you, updates",
            "Widgets for the home screen: **New apps**, **App updates**",
        ],
        built=[
            '`tgzr.edge.nice_apps.hub`, a NiceApp with `client_api=">=4,<5"`',
            "`HubSource` is what pages read; `IndexSource` the only one",
            "Reads indexes in a background thread, every 15 min at most",
            "The cached catalog shows at once, and offline",
            "Never imports a package: wheels are read as zip files",
        ],
        dev=[
            "Nothing to deploy: publish a wheel to an index the org uses",
            "The indexes come from the org, through `PackageInstaller`",
            "Stars or reviews would be another `HubSource`, merged",
            "Preferences page: **clear the cache** to read everything again",
        ],
    )


STORE_NOTES = """
**D70** made the hub client-only: there is no store server. The hub is a NiceApp
(`tgzr.edge.nice_apps.hub`) running in each org client, and it lists what the org's package indexes
hold. Publishing an app is publishing a wheel; nothing has to be registered anywhere.

**For users:** Discover shows featured products, topics, "New and updated" and everything, with a
search box. Products can be browsed by publisher and by source index when there are several. A type
filter (apps, look and feel, extensions, org modules, reactors) stays the same across pages until
the client restarts. Installed lists the user's own apps, those provided by the org or by TGZR, and
how many updates are available. The `new_apps` and `updates` widgets go on the home screen.

**Inside:** pages read a `HubSource` (`hub/source.py`): `entries()`, `installed()`, `asset()`,
`refresh()`. `IndexSource` wraps a `Catalog` under `<home>/cache/hub`; it asks
`PackageInstaller.indexes()` for the indexes, and `load_indexes()` asks the org when they are not
known yet (signed out: "Sign in to your organization to see its apps."). A refresh runs in a
thread; pages poll `source().version` to redraw.

**For developers:** the source is the extension point: stars, reviews or trust levels would be
another source merged in `HubSource`, without changing the pages. That is a design note, not built.
"""

# -- 4. reading indexes --------------------------------------------------------------------


def indexes(s: SlideContext) -> None:
    concept(
        s,
        "Reading package indexes",
        subtitle="The simple API, the newest wheel, read once",
        used=[
            "You see what your org's indexes offer, the org's index first",
            "A product on several indexes is shown once, from the first",
            "An unreachable index: you see what was found before",
            "New releases appear within 15 minutes",
        ],
        built=[
            "`list_projects`: a devpi stage's own projects, else the root",
            "PEP 691 JSON when offered, else the PEP 503 HTML page",
            "Newest final release, a `none-any` wheel when there is one",
            "Entry keyed by the wheel's **sha256**: read once, checked",
            "Wheels over 50 MB are not read; 500 projects per root",
        ],
        dev=[
            "`Catalog(folder).refresh(index_url, http)` returns a report",
            "`catalog.entries(indexes)`: products, by title",
            "`READER_VERSION = 4`: older entries are read again",
            "The cache is shared by every org client of the home",
        ],
    )


INDEXES_NOTES = """
The catalog lives in `tgzr.libs.package_management.catalog`; listing files is in `.index`.

**Listing projects** (`list_projects`): for a devpi stage the hub asks the stage itself and takes its
own projects (not its bases', which would be all of PyPI on a mirror). Any other index is read through
its simple root, capped at `MAX_PROJECTS` (500). Each project's files come from `index_files`: the
PEP 691 JSON form when the index offers it (`application/vnd.pypi.simple.v1+json`), else the PEP 503
HTML page.

**Picking a wheel** (`_pick_wheel`): the newest version that is not a pre-release (unless there is
nothing else), not yanked, preferring a `none-any` wheel.

**Reading it once:** the entry is stored under the wheel's sha256 (`entries/<sha256>.json`, images
under `assets/<sha256>/`). A known key is not downloaded again. A download is checked against the
index's sha256, and wheels bigger than 50 MB (`MAX_WHEEL_BYTES`) are recorded with a problem instead.
One failing project never stops the others; an index error keeps the cached projects and records the
error, which the pages show as "Some sources could not be reached".

**The reader version** (V3-D43): `READER_VERSION` is 4 (2 added services; 3 added actions, action
contexts and extensions, V3-D59; 4 added `deprecated`). An entry read by an older reader counts as missing, so a newer hub
reads it again even though another org's older hub filled the shared cache first.
"""

# -- 5. hub data ---------------------------------------------------------------------------

HUB_DATA = """
title = "Entity Browser"
tagline = "Browse your organization's entities in columns"
publisher = "TGZR"
icon = "hub_assets/icon.svg"
topics = ["productivity"]
provides = [
    "A Browse page: columns from the top-level entities down",
]

[permissions]
"entities:read" = "See the entities you have access to"

[action_contexts."entity_browser.entity_menu"]
title = "Entity menu"
kind = "menu"
item = "EntityRef"
"""


def hub_data(s: SlideContext) -> None:
    split(
        s,
        "Hub data: the store page in the wheel",
        [
            "`tgzr_hub_data.toml` next to the package's `__init__.py`",
            "**Every field is optional**: each falls back to the metadata",
            "Title: README's first header; tagline: the summary",
            "Publisher: authors; links: `project_urls` with known labels",
            "Images ship in the wheel (`hub_assets/`): icon 512 KB, screenshots 4 MB",
            "Nothing is fetched from the web: no homepage, no favicon",
        ],
        HUB_DATA,
        lang="toml",
        caption="entity_browser/tgzr_hub_data.toml (shortened)",
        size=26,
        left_w=620,
    )


HUB_DATA_NOTES = """
The store page comes **only from the wheel** (`catalog.py`): first `tgzr_hub_data.toml`
(`HUB_DATA_FILE`), validated by the `HubData` pydantic model, then fallbacks from the package
metadata for whatever it leaves out:

- **title**: the README's first header unless it is just the package name, else the distribution
  name as published (never its last word: "Core" tells users nothing);
- **tagline**: the summary (`description` in pyproject);
- **description**: `description`, or `description_file`, or the README (only the part between
  `<!-- hub:start -->` and `<!-- hub:end -->` when marked);
- **publisher**: the author or maintainer;
- **links** (`[links]`: website, documentation, help, report_problem, community, changelog, source):
  `project_urls` whose labels it recognizes ("Homepage", "Issues", "Changelog"...).

Other fields have no fallback: `icon` and `screenshots` (png, jpg, webp, gif or svg, inside the
package: icon up to 512 KB, screenshots up to 4 MB), `topics` (a fixed list: communication, planning,
review, assets, production, rendering, productivity, customization, developer, examples),
`provides` (what it adds, in plain words), `org_modules` and `[permissions]` (V3-D40),
`namespace` (an org module's), and the generated `[services]`, `[actions]` and `[action_contexts]`.

Unknown fields or bad values are a **hub data problem** shown on the store page: the model forbids
extra fields, so a hub older than the field reports it (depend on the release that adds it).
"""

# -- 6. kinds ------------------------------------------------------------------------------


def kinds(s: SlideContext) -> None:
    s.title("What the hub lists")
    s.text("Installed on your desktop", 160, 205, 760, size=30, align="center", classes="dd-col-head font-bold")
    s.text(
        "Advertised: they run in or beside the org",
        1000,
        205,
        760,
        size=30,
        align="center",
        classes="dd-col-head font-bold",
        step=2,
    )
    w, h = 720, 120
    nodes = [
        Node(
            "app",
            "App",
            180,
            270,
            w,
            h,
            icon="app",
            sub="tgzr.edge.nice_client.plugins",
            info="A NiceApp. Listed by its entry point alone, hub data or not.",
        ),
        Node(
            "look",
            "Look and feel",
            180,
            430,
            w,
            h,
            icon="brush",
            sub="tgzr.libs.nice.branding / .themes",
            info="A branding (logo, favicon, default theme) or a package adding themes (V3-D41). Listed by its "
            "entry point alone.",
        ),
        Node(
            "extension",
            "Extension",
            180,
            590,
            w,
            h,
            icon="puzzle",
            sub="tgzr.edge.actions / tgzr.edge.services",
            accent=True,
            info="An action package or a service package without an app (V3-D59). Listed only with hub data: a "
            "library can hold a service package as a side part. Installed like an app.",
        ),
        Node(
            "module",
            "Org module",
            1020,
            270,
            w,
            h,
            icon="server",
            sub="tgzr.orgs.modules",
            step=2,
            info="Runs inside the org. Its page says whether your org has it (module version) and gives the "
            "requirement to hand to an admin, with its [org] extra when it has one (V3-D42).",
        ),
        Node(
            "reactor",
            "Reactor",
            1020,
            430,
            w,
            h,
            icon="spark",
            sub="tgzr.orgs.reactors",
            step=2,
            info="Runs beside the org as a service. Its page gives the `uvx` command that runs it and a link to "
            "its documentation (V3-D42).",
        ),
        Node(
            "library",
            "Without hub data",
            1020,
            590,
            w,
            h,
            icon="eye",
            sub="modules, reactors, extensions",
            step=3,
            info="A module, a reactor or an extension without hub data is a library's side part: the hub does not "
            "list it. A package holding a module or a reactor is never also an extension.",
        ),
    ]
    diagram(s, nodes)
    points(
        s,
        [
            "One type filter on every page: **Apps, Look and feel, Extensions, Org modules, Reactors**.",
            "Kinds come from **entry point groups** (`KIND_GROUPS`); the hub never runs the code.",
        ],
        x=180,
        y=770,
        w=1560,
        size=27,
        step=3,
    )


KINDS_NOTES = """
A product's kinds come from its entry point groups (`KIND_GROUPS` in `catalog.py`):

| group | kind |
|---|---|
| `tgzr.edge.nice_client.plugins` | app |
| `tgzr.libs.nice.branding`, `tgzr.libs.nice.themes` | look and feel |
| `tgzr.edge.actions`, `tgzr.edge.services` | extension |
| `tgzr.orgs.modules` | org module |
| `tgzr.orgs.reactors` | reactor |

**Installed** (`INSTALLABLE_KINDS`): apps, looks and extensions become the user's packages on the
desktop. **Advertised** (V3-D42): org modules run inside the org and reactors beside it, so nobody
installs them from the hub. A module's page says whether the user's org has it (its module version
from the org's `/info`, matched by the hub data `namespace`, else the entry point name) and gives
the requirement for an admin (`<package>[org]==<version>` when the package has an `[org]` extra).
A reactor's page gives `uvx --from <package>==<version> <script>`.

**Listed on purpose:** apps and looks are listed by their entry point. Modules, reactors and
extensions only when the publisher shipped hub data (`CatalogEntry.is_product`): `tgzr.dcc.core`
holds a module and a service package as side parts. V3-D59 adds one rule: a package holding a module
or a reactor is never also an extension; its service package is for DCC sessions or scripts.

tgzr.core's repository tests require hub data, with a title and a tagline, for every package the
hub lists.
"""

# -- 7. store page -------------------------------------------------------------------------


def store_page(s: SlideContext) -> None:
    concept(
        s,
        "The store page",
        subtitle="What it adds, and what it needs before you press Get",
        used=[
            "Title, tagline, publisher, screenshots, **What it adds**",
            "**What it needs from your organization**: modules, permissions",
            "**Services**: provides and needs, linked to the other apps",
            "**Actions**: what it adds, and in which apps",
            "Get, Open, Update, Remove; **Details** for versions",
        ],
        built=[
            "Modules: from the org's module versions; missing ones warn",
            "Permissions: `access.check` on `org:self`, one per permission",
            "Services: matched by contract across catalog entries",
            "Actions: context globs matched against offered contexts",
            "Information only: nothing is blocked",
        ],
        dev=[
            '`org_modules = ["tasks>=1.0"]` in hub data',
            '`[permissions]`: `"tasks:write" = "Assign tasks"`',
            "`[services]`, `[actions]`, `[action_contexts]`: generated",
            "Write for users: no package names in the title or tagline",
        ],
    )


STORE_PAGE_NOTES = """
The store page (`/app/{name}`) shows the hub data merged with its fallbacks, then three sections that
connect the product to the user's org and to other products.

**What it needs from your organization** (V3-D40): `org_modules` lists the module specs its pages
check with `app.modules_available([...])`. The hub reads the org's modules and versions and warns
"(not installed)" or "the org has 0.9", linking to the module's own hub page when the hub lists it.
`[permissions]` maps each permission to why, in words; the hub asks the org `access.check` on
`org:self` for each one, through the org relations bound to it. Name permissions, never groups or
relations: each org grants them its own way. Nothing is blocked; an org that cannot answer just gets
no marks.

**Services** (V3-D43): what the app provides, with the apps that use it and the other providers,
and what it needs, with the apps that provide it, "Provided by TGZR" for the client's own services,
or a warning when no app in the hub does.

**Actions** (V3-D59): for a provider, each action and the apps whose contexts its patterns match
("In TGZR's Context page" for `manage.context`); for a host app, each context it offers and the
packages adding actions to it.

The buttons follow `PackageInstaller.status(name)`: Get, Open, Update, Remove, "Installed: restart to
use it", or "Provided by your organization" / "Part of TGZR" for packages the user cannot remove.
"""

# -- 8. installing and updates -------------------------------------------------------------


def installing(s: SlideContext) -> None:
    concept(
        s,
        "Installing and updating",
        subtitle="Your packages, an overlay on the org's UI lock (V3-D22)",
        used=[
            "**Get**, then **Restart now** when the banner asks",
            "Your apps follow you: the list is a user document",
            "An org update: the header's **update available** chip",
            "Updates apply **only when you ask** (D63)",
            "A failed install changes nothing, in plain words",
        ],
        built=[
            "The client runs in a lock-hash environment the agent built",
            "List in `manage/packages`; agent: org lock + yours, overlay",
            "The org lock is a constraint: yours never move its pins",
            "Checks the org's UI lock every 15 min; prefetches it",
            "Restart: the agent restarts the client in the new one",
        ],
        dev=[
            "`installer = app.require(PackageInstaller)`",
            "`installer.get().install(name)`, in `run.io_bound`",
            "`status(name)`: `AVAILABLE`, `INSTALLED`, `PROVIDED`...",
            "`InstallError.message` for users, `.details` from uv",
            "`restart_needed`, `restart()`; `--dev-repo`: no restart",
        ],
    )


INSTALLING_NOTES = """
**The UI environment is a lock** (V3-D22): the org's `edge_requirements` answers with a lock (hash
and text) for the client version, the platform and the user's groups and relations on `org:self`;
the agent builds it once by hash and the client runs in it (`TGZR_LOCK_HASH`). The client never builds environments.

**The user's packages** (D61 amended) are the `manage/packages` user document, so they follow the
user to other machines. `PackageInstaller.install(name)` (Manage's `ClientInstaller`) adds the name
and asks the agent (`POST /clients/overlay`) to resolve the org lock plus the user's packages, the org
lock as constraints, into an **overlay lock**, and to build it. On failure the document is put back
and `InstallError` carries a sentence (`message`) and uv's text (`details`). One change at a time.

The states (`PackageState`): `AVAILABLE`, `INSTALLED` (the user's), `PROVIDED` (the client, the org's
lock or a dependency: not removable), `INSTALL_PENDING`, `REMOVE_PENDING`. The hub's banner says
"Your changes are ready. Restart to finish."; `restart()` asks the agent (`POST /clients/restart`).

**Updates** stay on request (D63): `UiEnvironment.watch` asks the org every 15 minutes
(`UPDATE_CHECK_INTERVAL`); a different lock hash is an update, prefetched by the agent, and Manage's
`update_tag` widget shows "update available", then "restart to update". For the user's own apps the
hub counts newer versions on Installed and in the App updates widget; Update installs
`<name>>=<version>` through the same overlay.
"""

# -- 9. trusted publishers -----------------------------------------------------------------


def publishers(s: SlideContext) -> None:
    concept(
        s,
        "Trusted publishers",
        subtitle="Which indexes code may come from, on the org and on the desktop",
        used=[
            "An org installs modules only from **trusted publishers**",
            "Desktops build only from indexes their org accepts",
            "Working for a partner org never trusts its code (V3-D26)",
            "A refused build names the publisher",
        ],
        built=[
            "`trusted_publishers`: publisher -> an index, or a list",
            "The first index is the publisher's **main** one",
            "Every module's index is checked in the org's `uv.lock`",
            "Agent: every index of a lock must be accepted, before a build",
            "`--find-links` or direct URLs in a lock are refused",
        ],
        dev=[
            '`Module(publisher="acme-dev", ...)`',
            "Env: `TGZR_ORG_TRUSTED_PUBLISHERS`, a JSON object",
            "`tgzr.orgs.org modules pin`: re-lock from main indexes",
            "Publish NiceApps to the index of the module declaring them",
        ],
    )


PUBLISHERS_NOTES = """
Trust is per **publisher**, and each publisher is tied to package indexes.

**On the org:** the setting `trusted_publishers` (env `TGZR_ORG_TRUSTED_PUBLISHERS`) maps a publisher
name to one index URL or a list of them; `platform` is TGZR's. `OrgSettings.publisher_indexes(name)`
gives a publisher's indexes, its **main** one first. A module declares `Module(publisher=...)`, and
the org checks in its `uv.lock` that every module came from one of its publisher's indexes. With
several indexes per publisher (for example a stage that inherits another), a module may be locked
from a secondary one: `tgzr.orgs.org modules pin` re-locks each module from its publisher's main
index, then runs the module check, and rolls back when that fails. Modules run with full access
inside the org: there is no sandbox, so trust is the control.

**On the desktop** (V3-D26): an org also declares which publishers its members' desktops accept
(`org.PublisherPolicy`, defaulting to its trusted publishers). Before building any environment, the
agent (`tgzr.edge.agent.policy`) reads the indexes a lock names and refuses one the member's home org
does not accept, naming the publisher; sources it cannot vouch for (`--find-links`, direct URLs) are
refused too. Linking to another org never implies trusting its publishers.

**For the hub:** apps reach desktops through modules' `edge_requirements`, resolved against the
trusted indexes, so publish NiceApps to the same trusted index as the module that declares them.
"""

# -- 10. hub-data commands -----------------------------------------------------------------

COMMANDS = """
uvx tgzr.tools.devops hub-data init    # a file to fill, from pyproject
uv run tgzr.tools.devops hub-data sync # services, actions, contexts
uvx tgzr.tools.devops hub-data check   # build the wheel, show it
"""

SYNCED = """
[services.requires]
"tgzr.edge.nice_client.installer.PackageInstaller" = "Installing apps"

[actions."entity_browser.use_as_context"]
title = "Make current"
contexts = ["entity_browser.*"]
"""


def commands(s: SlideContext) -> None:
    s.title("For publishers: hub-data")
    code(s, COMMANDS, 160, 210, 1600, lang="bash", caption="in the project folder", size=24)
    points(
        s,
        [
            "`sync` imports your code with `uv run`, in **your** project's environment",
            "It keeps titles you reworded; run it again after a change",
            "`check` fails when the hub data no longer matches the code",
        ],
        x=160,
        y=450,
        w=640,
        size=27,
        step=2,
    )
    code(
        s,
        SYNCED,
        840,
        450,
        920,
        lang="toml",
        caption="written by sync (hub and entity browser)",
        step=2,
        size=20,
    )


COMMANDS_NOTES = """
`tgzr.tools.devops` (`hub_data.py`) is the publisher's side of the hub.

- **`hub-data init`** writes a `tgzr_hub_data.toml` next to the package's `__init__.py` (the module
  its first tgzr entry point names), prefilled from `pyproject.toml`; put images in `hub_assets/`.
- **`hub-data sync`** (V3-D43, V3-D59) imports the apps, action packages and service packages of the
  project in the project's own environment (`uv run`): the hub itself never imports anything. It
  writes `[services]` (contract `module.Class` -> a title for users, `provides` and `requires`),
  `[actions."<provider>.<id>"]` (title, contexts) and `[action_contexts."<app>.<name>"]` (title,
  kind, item type, selection). Titles you reworded are kept.
- **`hub-data check`** builds the wheel and reads it exactly as the hub does (`read_wheel`,
  `build_entry`): it prints every field and whether it came from hub data or a fallback, and exits 1
  on a problem: a bad field, a missing image, a package the hub would not list, or hub data that no
  longer matches the code.

Write for users: no package names or API words in the title, tagline or `provides`. Run `check`
before each release; the `tgzr-packaging-release` skill puts it in the release steps, and
tgzr.core's own tests check its apps the same way.
"""

SLIDES = [
    Slide(title="The hub", render=divider, steps=2, notes=DIVIDER_NOTES),
    Slide(title="The hub, end to end", render=hub_map, steps=3, notes=MAP_NOTES),
    Slide(title="A client-only store", render=store, steps=3, notes=STORE_NOTES),
    Slide(title="Reading package indexes", render=indexes, steps=3, notes=INDEXES_NOTES),
    Slide(title="Hub data", render=hub_data, steps=2, notes=HUB_DATA_NOTES),
    Slide(title="What the hub lists", render=kinds, steps=3, notes=KINDS_NOTES),
    Slide(title="The store page", render=store_page, steps=3, notes=STORE_PAGE_NOTES),
    Slide(title="Installing and updating", render=installing, steps=3, notes=INSTALLING_NOTES),
    Slide(title="Trusted publishers", render=publishers, steps=3, notes=PUBLISHERS_NOTES),
    Slide(title="For publishers: hub-data", render=commands, steps=2, notes=COMMANDS_NOTES),
]
