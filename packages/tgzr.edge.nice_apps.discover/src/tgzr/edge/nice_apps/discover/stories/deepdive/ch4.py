"""Chapter 4 of the Tech Deep Dive: extending apps.

Typed services between apps (D65, V3-D48) and service packages; actions contributed into the
contexts host apps declare (V3-D58), with their dialogs; extensions in the hub (V3-D59).
"""

from __future__ import annotations

from ...deck import Slide, SlideContext
from .dkit import Edge, Node, chapter, code, concept, diagram, points, split

# -- 1. divider ----------------------------------------------------------------------------


def divider(s: SlideContext) -> None:
    chapter(
        s,
        4,
        "Extending apps",
        "Apps share typed services, and packages add actions to apps they do not own.",
        [
            "services",
            "provide / require",
            "tgzr.libs.services",
            "service packages",
            "actions",
            "action contexts",
            "dialogs",
            "extensions",
        ],
    )


DIVIDER_NOTES = """
Apps rarely live alone. This chapter covers the two ways TGZR lets code extend other code on the
desktop, and how the hub shows both.

- **Services** (D65, amended by V3-D48): an app, a DCC plugin or a service package implements a
  typed contract; others require it. One resolution per process picks the implementation, with
  priorities, so a studio can replace a vendor's behaviour without forking it. The mechanism lives in
  `tgzr.libs.services`, a package without dependencies, shared by the client, DCCs and scripts.
- **Actions** (V3-D58, client API 3.2): host apps declare **action contexts** (a toolbar, a menu, a
  widget slot) as part of their API; actions come from apps or from **action packages** without an
  app. Matching is declarative, dialogs come from pydantic models, errors never break a page.
- **Extensions** (V3-D59): an action package or a service package with hub data is listed and
  installed from the hub like an app.

Every snippet in this chapter uses the real API; the `entity_browser` app is the host shown.
"""

# -- 2. map --------------------------------------------------------------------------------


def extend_map(s: SlideContext) -> None:
    s.title("Two ways to extend an app")
    w, h = 280, 110
    nodes = [
        Node(
            "base",
            "Base app",
            170,
            250,
            w,
            h,
            icon="app",
            sub="contract + default",
            info="Defines the contract (an abstract subclass of `Service`) and usually its own implementation at "
            "`ServicePriority.DEFAULT`. Its package version is the contract's version.",
        ),
        Node(
            "contract",
            "Contract",
            820,
            250,
            w,
            h,
            icon="puzzle",
            sub="a Service subclass",
            accent=True,
            info="An abstract class with typed methods. Consumers import it from the base package and get one "
            "implementation per process, whoever provides it.",
        ),
        Node(
            "consumer",
            "Consumer app",
            1470,
            250,
            w,
            h,
            icon="app",
            sub="app.require",
            info="Declares the contract at module level; `.get()` gives the bound implementation. Refused when "
            "nobody provides it, or on a tie at the highest priority.",
        ),
        Node(
            "svcpkg",
            "Service package",
            820,
            500,
            w,
            h,
            icon="cube",
            sub="tgzr.edge.services",
            info="Implementations without an app and without a UI toolkit: loaded by the client, by "
            "`tgzr run --with-services` scripts and by DCC runtimes (V3-D48).",
        ),
        Node(
            "manage",
            "Manage",
            1470,
            500,
            w,
            h,
            icon="eye",
            sub="Plugins, Actions",
            step=3,
            info="Manage's Plugins page lists every service, its provider, the other providers and the apps using "
            "it, and refused packages. Its Actions page lists every action, its errors and the user's switches.",
        ),
        Node(
            "host",
            "Host app",
            170,
            760,
            w,
            h,
            icon="window",
            sub="action_context",
            step=2,
            info="Declares action contexts (`<app>.<name>`: part of its API) and places them in its pages with "
            "`ActionBar`, `ActionMenu`, `ActionContextMenu` or `ActionSlot`. It renders the actions.",
        ),
        Node(
            "actpkg",
            "Action package",
            820,
            760,
            w,
            h,
            icon="spark",
            sub="tgzr.edge.actions",
            step=2,
            info="Actions without an app (an `ActionPackage`); an app can contribute actions too, with "
            "`@app.action`. Each says where it applies; the host decides how it looks.",
        ),
        Node(
            "hub",
            "Hub",
            1470,
            760,
            w,
            h,
            icon="gift",
            sub="extensions",
            step=3,
            info="An action or service package with hub data is an extension (V3-D59): listed and installed like "
            "an app; store pages link actions to the apps offering their contexts.",
        ),
    ]
    edges = [
        Edge("base", "contract", "defines"),
        Edge("consumer", "contract", "requires"),
        Edge("svcpkg", "contract", "provides"),
        Edge("actpkg", "host", "actions", step=2),
        Edge("hub", "actpkg", "installs", step=3, dashed=True),
        Edge("manage", "svcpkg", "lists", step=3, dashed=True),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 950, 1600, size=22, align="center", classes="opacity-60", step=3)


MAP_NOTES = """
The top half is **services**: a base package defines a contract and usually a default
implementation; consumers require the contract; any provider (another app, a DCC plugin, a service
package) may implement it, and each process binds one implementation per contract. The bottom half
is **actions**: a host app offers places in its pages (action contexts) and renders whatever actions
match there, whether they come from another app or from an action package.

The two meet in two places. **Manage** (the client's builtin app) shows both: the Plugins page lists
every service with its provider, the other providers and the apps using it, plus refused packages;
the Actions page lists every action, where it applies, its errors, and lets each user switch actions
off. The **hub** lists action and service packages as extensions when they ship hub data, and its
store pages show both sides: who provides and who needs a service, which apps offer the places an
action targets, which packages add actions to a host app.

The decisions: D65 (typed services between apps), V3-D48 (one mechanism for every runtime), V3-D58
(actions), V3-D59 (extensions in the hub). Services arrived with client API 2.5, actions with 3.2.
"""

# -- 3. services concept -------------------------------------------------------------------


def services(s: SlideContext) -> None:
    concept(
        s,
        "Typed services between apps",
        subtitle="D65: a contract, providers, consumers; one binding per process",
        used=[
            "An app uses another app's feature without knowing its code",
            "A studio swaps in its own implementation, no fork",
            "Manage's **Plugins** page: each service, provider, users",
            "A missing provider refuses the app, with the reason",
        ],
        built=[
            "Contract: an abstract subclass of `Service`",
            "Highest `ServicePriority` wins: DEFAULT < PROD < BETA < DEV",
            "A tie at the top: consumers refused, both providers named",
            "Missing providers refuse in cascade; cycles are refused",
            "Providers set up first; one instance per process",
        ],
        dev=[
            "`app.provide(Contract, Impl, priority=...)`",
            "`ref = app.require(Contract)` at module level",
            "`ref.get()` in handlers, never at import time",
            "Depend on the base package: its range is the contract's",
            "Tests: `NiceAppManager(report, services={C: fake})`",
        ],
    )


SERVICES_NOTES = """
A **contract** is an abstract subclass of `Service` with typed methods. The **base package** (often
an app) defines it and usually provides a default implementation at `ServicePriority.DEFAULT`. A
**consumer** adds the base package to its dependencies (that version range is the contract's
version, checked by the org's resolution), imports the contract and calls `app.require(Contract)` at
module level. Another app implements it with `app.provide(Contract, Impl)`, `PROD` by default.

**Resolution** (`tgzr.libs.services.resolve`) runs once per client process, over every provider:

- the highest priority wins: `DEFAULT` < `PROD` < `BETA` < `DEV`;
- two providers at the highest priority are a **conflict**: the consumers are refused and the reason
  names both providers, until one is removed;
- a consumer of a contract nobody provides is refused, and so are the consumers of what it provides;
  providers depending on each other in a cycle are refused;
- `@setup`, `@startup` and `@connect` run for providers before their consumers; a provider whose
  `@setup` fails is refused and the consumers get the next provider.

`ref.get()` returns one instance per process; it raises `ServiceNotReady` before the provider's setup
ran (so never call it at import time), `ServiceMissing` or `ServiceConflict`. Manage's Plugins page
lists every service, its provider, the other providers and the apps using it. In tests,
`NiceAppManager(report, services={Contract: Fake(app)})` replaces any provider.
"""

# -- 4. services code ----------------------------------------------------------------------

PROVIDER = """
from abc import abstractmethod
from tgzr.edge.nice_client.services import Service, ServicePriority

class TicketService(Service):  # the contract
    @abstractmethod
    def open_count(self) -> int: ...

class DefaultTickets(TicketService):  # built once, with the app
    def open_count(self) -> int:
        session = self.provider.context.session  # read at call time
        return len(session.query("tickets.open_tickets", {}))

app.provide(TicketService, DefaultTickets,
            priority=ServicePriority.DEFAULT)
"""

CONSUMER = """
from acme_tickets_app.services import TicketService

tickets = app.require(TicketService)

@app.page("/")
def index() -> None:
    ui.label(str(tickets.get().open_count()))  # typed
"""


def services_code(s: SlideContext) -> None:
    s.title("A contract, a provider, a consumer")
    code(s, PROVIDER, 160, 190, 1600, caption="the base app: contract and default implementation", size=20)
    code(s, CONSUMER, 160, 700, 1600, caption="another app: depends on the base package", step=2, size=20)


SERVICES_CODE_NOTES = """
The base app's package holds the contract and its own implementation. The implementation reads
`self.provider.context.session` **when a method is called**, never in `__init__`: an implementation
is built once per process, and the user changes context (or signs in) later. `self.app` still works
as an alias of `self.provider` for D65 code; `self.provider` is what works in every runtime.

The consumer imports the contract from the base package (a normal dependency) and keeps the
`ServiceRef` that `require` returns. `tickets.get()` is typed: an editor completes `open_count`.

**Another implementation** comes from an app that also requires the base package, subclasses the
contract and calls `app.provide(TicketService, AcmeTickets)` (`PROD` by default, so it wins over the
base app's `DEFAULT`). Subclassing the base app's implementation also works but ties you to its
internals. A `DEV` implementation wins over everything: handy while developing a replacement.

The hub learns about services from hub data: `tgzr.tools.devops hub-data sync` writes `[services]`
(`provides` and `requires`, contract -> title) from these calls, so the store page can say "Provides:
...", "Needs: ...", and link the apps on each side (V3-D43). The names `tickets.open_tickets` and
`acme_tickets_app` are an example; the API calls are the client's.
"""

# -- 5. one mechanism, every runtime -------------------------------------------------------


def runtimes(s: SlideContext) -> None:
    s.title("One mechanism, every runtime")
    w, h = 340, 110
    nodes = [
        Node(
            "apps",
            "NiceApps",
            170,
            230,
            w,
            h,
            icon="app",
            sub="app.provide / require",
            info="In the client: unchanged since D65.",
        ),
        Node(
            "plugins",
            "DCC plugins",
            170,
            400,
            w,
            h,
            icon="brush",
            sub="provides = (...)",
            step=2,
            info="Class attributes `provides = (Provide(...),)` and `requires = (...)`, read before any "
            "registration, plus the DCC integration's `PROVIDES` defaults.",
        ),
        Node(
            "packages",
            "Service packages",
            170,
            570,
            w,
            h,
            icon="cube",
            sub="tgzr.edge.services",
            step=2,
            info="A `ServicePackage` from an entry point, importing no UI toolkit; `runtimes` limits it to "
            "client, dcc or script.",
        ),
        Node(
            "resolve",
            "One resolution",
            790,
            400,
            w,
            h,
            icon="tree",
            sub="per process",
            accent=True,
            step=3,
            info="`tgzr.libs.services.resolve`: priorities, conflicts, missing providers in cascade, cycles. "
            "Providers set up before their consumers.",
        ),
        Node(
            "registry",
            "Registry",
            1410,
            400,
            w,
            h,
            icon="key",
            sub="get(contract)",
            step=3,
            info="`ServiceRegistry`: builds each implementation once, `get(contract)`, test overrides.",
        ),
    ]
    edges = [
        Edge("apps", "resolve", step=3),
        Edge("plugins", "resolve", step=3),
        Edge("packages", "resolve", step=3),
        Edge("resolve", "registry", "binds", step=3),
    ]
    diagram(s, nodes, edges)
    points(
        s,
        [
            "`tgzr.libs.services`: **no dependencies**, so it runs inside DCCs; the client re-exports it.",
            "Portable code uses only `self.provider.name` and its context's `session` and `entity`.",
            "Runtimes: the **client**, a **DCC** (Blender), a **script** (`tgzr run --with-services`).",
        ],
        x=170,
        y=740,
        w=1580,
        size=27,
        step=3,
    )


RUNTIMES_NOTES = """
**V3-D48** (an amendment of D65, asked for by a studio integrating TGZR) moved the mechanism out of
the client into `tgzr.libs.services`, a package without dependencies that holds `Service`,
`ServicePriority`, `Provide`, `Provision`, `ServiceRef`, the errors, `resolve` and `ServiceRegistry`.
`tgzr.edge.nice_client.services` re-exports it, so D65 code keeps working.

**Three kinds of provider, one resolution per process:** NiceApps in the client; DCC plugins
(`provides` and `requires` class attributes, plus the integration's `PROVIDES` defaults) in a DCC;
**service packages** from the `tgzr.edge.services` entry point group, loaded by the client, by
`tgzr run --with-services` scripts (`current.service(Contract)`) and by DCC runtimes. The same rules
apply everywhere, and the messages name the runtime's providers ("no app provides it" in the
client, "no plugin provides it" in a DCC).

**The provider protocol:** `Service.provider` has a `name` and a `context` with `session` and
`entity`. Code that only uses those works in every runtime. `session` can be `None` in an offline
client and raises in a DCC the agent did not start. A service package's implementations get a
`PackageProvider` whose context has **only** `session` and `entity`, in the client too, so code that
reaches for the client's `host` or `agent` fails in the client's tests, not later in Blender.

The DCC loading order follows: import every plugin class, resolve, register providers before
consumers. A studio can thus replace a vendor DCC plugin's service at a higher priority.
"""

# -- 6. service package --------------------------------------------------------------------

SVC_PACKAGE = """
# studio_naming/services.py: imports no UI toolkit
from tgzr.libs.services import Provide, ServicePackage
from studio_naming.naming import NamingService, StudioNaming

package = ServicePackage(
    "studio_naming",
    provides=(Provide(NamingService, StudioNaming),),  # PROD
    runtimes=("client", "script"),  # empty: everywhere
)
"""

SVC_ENTRY = """
[project.entry-points."tgzr.edge.services"]
studio_naming = "studio_naming.services:package"
"""


def service_package(s: SlideContext) -> None:
    s.title("A service package")
    code(s, SVC_PACKAGE, 160, 200, 1100, caption="studio_naming/services.py", size=22)
    code(s, SVC_ENTRY, 160, 580, 1100, lang="toml", caption="pyproject.toml", step=2, size=22)
    points(
        s,
        [
            "Set up **before** the apps, in the same resolution",
            "A package named like an app is refused",
            'Real one: `tgzr.dcc.core`\'s headless `DccUI`, `runtimes=("script",)`',
            "Tests: `NiceAppManager(report, packages=[package])`",
        ],
        x=1300,
        y=200,
        w=460,
        size=25,
        step=2,
    )


SERVICE_PACKAGE_NOTES = """
A **service package** provides services without being an app: the module that defines it must not
import a UI toolkit (no NiceGUI, no Qt), because DCCs and scripts load it too.

`ServicePackage(name, provides=(...), requires=(...), runtimes=(...))`: `provides` is a sequence of
`Provide(contract, implementation, priority)` (`PROD` unless told otherwise); `requires` lists the
contracts it uses; `runtimes` limits it to some of `"client"`, `"dcc"` and `"script"` (empty means
everywhere). A package for another runtime is skipped there, not refused. The entry point in the
`tgzr.edge.services` group names the `ServicePackage` object.

In the client, service packages are bound with the apps in one resolution and set up first; a
package named like an app is refused, and Manage's Plugins page shows the refusals. In a DCC,
refused packages are listed with the plugins in the TGZR menu. A real example in tgzr.core is
`tgzr.dcc.core`'s `HEADLESS_UI`: a printing `DccUI` (V3-D53) at `DEFAULT` priority for scripts only.

In tests, `NiceAppManager(report, packages=[package])` binds a package without installing an entry
point. With hub data, a service package that has no app is an **extension** the hub lists and
installs (V3-D59); `hub-data sync` writes its services into `[services]`. A package that also holds
an org module or a reactor (like `tgzr.dcc.core`) stays a module in the hub: its service package is
for DCC sessions or scripts. `studio_naming` is an example name.
"""

# -- 7. actions concept --------------------------------------------------------------------


def actions(s: SlideContext) -> None:
    concept(
        s,
        "Actions and action contexts",
        subtitle="V3-D58: commands added to other apps' pages, where they offer",
        used=[
            "A **Submit render** button in the entity details pane",
            "A right-click menu on entities, filled by other packages",
            "Greyed out with a reason when it cannot run now",
            "Manage's **Actions** page: switch any action off for you",
        ],
        built=[
            "A host declares `<app>.<name>`: toolbar, menu or widget",
            "The host renders title, icon, group, `order` (higher first)",
            "Matching: contexts, item type, entity types, selection...",
            "... org modules, then a cheap `when(ctx)`",
            "`enabled(ctx)` returning a string greys it out with why",
        ],
        dev=[
            "`app.action_context(name, kind=, item=, selection=)`",
            "`ActionBar`, `ActionMenu`, `ActionContextMenu`, `ActionSlot`",
            "`@app.action(...)` in an app, or an `ActionPackage`",
            '`client_api=">=3.2,<4"`',
            "Contexts today: `entity_browser.*`, `manage.context`, `manage.entity_path` (every entity path)",
        ],
    )


ACTIONS_NOTES = """
**Actions** (V3-D58, client API 3.2) let a package add commands to apps it does not own, in the
places those apps offer. The design is in `V3/actions.md`; the code in
`tgzr.edge.nice_client.actions`.

**Action contexts** are declared by host apps: `app.action_context(name, kind=..., item=...,
selection=..., title=...)` gives an `ActionContextInfo` named `<app>.<name>`. Its name and item type
are part of the app's public API. `kind` is `"toolbar"` (placed with `ActionBar`: a button per
action), `"menu"` (`ActionMenu` in a button, `ActionContextMenu` on right click) or `"widget"`
(`ActionSlot`: each action renders its own widget). Contexts today: `entity_browser.detail_pane`,
`entity_browser.entity_menu` and Manage's `manage.context`.

**Hosts render actions from metadata**: title, icon, tooltip, group (menu sections) and order
(higher first, ties by id); only a `widget=True` action renders itself. Menus stay consistent, and
actions are listable (Manage, the hub).

**Matching is declarative**: `contexts` (names or globs), `item` (the context's item type),
`entity_types`, `selection` (`none`, `one`, `many`, `any`), `modules` (org module specs: hidden when
the org lacks them), then `when(ctx)`. They run on every render, so `when` and `enabled` must be
quick and never call the org. `enabled` returning a string greys the action out with that reason.

Not in this version: item decorations, an org-wide switch, a command palette, actions in DCC menus.
"""

# -- 8. host app code ----------------------------------------------------------------------

HOST = """
from tgzr.edge.nice_client.actions import ActionBar, ActionContextMenu
from tgzr.edge.nice_client.actions import has_candidates
from tgzr.edge.nice_client.context import EntityRef

detail_pane = app.action_context(
    "detail_pane", kind="toolbar", item=EntityRef, title="Entity details")
entity_menu = app.action_context(
    "entity_menu", kind="menu", item=EntityRef, title="Entity menu")

# in the browse page:
menus = has_candidates(entity_menu)  # any action may apply?
...
        if menus:
            ActionContextMenu(entity_menu, item=ref)  # right click
...
ActionBar(detail_pane, item=ref)  # under the details
"""


def host_code(s: SlideContext) -> None:
    split(
        s,
        "A host app offers places",
        [
            "Declared **at module level**: part of the app's API",
            "Placed in pages; `item` and `selection` are values or callables",
            "`refresh()` renders the actions again",
            "Markers for tests: `action-<id>`, `action-menu-<id>`",
        ],
        HOST,
        caption="entity_browser: app.py and browse_page.py (shortened)",
        size=26,
        left_w=560,
    )


HOST_NOTES = """
This is the Entity Browser, shortened from `app.py` and `browse_page.py`. It declares two contexts
at module level (`detail_pane`, a toolbar, and `entity_menu`, a menu), both with `item=EntityRef`,
the one entity reference class shared by clients and DCCs (V3-D51).

In its pages it places them: an `ActionBar` under the selected entity's details, and an
`ActionContextMenu` on each row of the columns. `has_candidates(context)` tells whether any action may
apply to that context at all, so the browser skips building a context menu per row when no package
adds anything there. `item` and `selection` can be values or callables read at render time, and
`element.refresh()` renders the actions again (an `ActionResult.refresh_actions()` does that for
every action element of the page).

The browser also contributes an action to its own contexts, `use_as_context`, with
`@app.action(..., contexts=["entity_browser.*"], order=1000, enabled=...)`: its `enabled` returns
"Already the context" when the entity is already the client's context, which greys the button out
with that reason.

The hub data of a host lists its `[action_contexts]` (title, kind, item, selection), written by
`hub-data sync`; the store page then says "Offers a place for actions" and links the packages adding
actions there. Tests find the rendered actions by their markers: `action-<id>` in toolbars,
`action-menu-<id>` in menus.
"""

# -- 9. action package ---------------------------------------------------------------------

ACTION_PKG = """
from nicegui import run
from tgzr.edge.nice_client.actions import (
    ActionCtx, ActionPackage, ActionResult, action)
@action("submit_render", title="Submit render", icon="movie",
        contexts=["entity_browser.*"], item=EntityRef,
        entity_types=("shot",), modules=["jobs"], group="farm")
async def submit_render(ctx: ActionCtx) -> ActionResult | None:
    values = await ctx.ask(RenderForm, title="Render")
    if values is None:  # cancelled
        return None
    session = ctx.app.session
    job = await run.io_bound(submit, session, ctx.item, values)
    return ActionResult.notify(f"Render job {job} submitted")

package = ActionPackage("studio_farm", actions=[submit_render])
"""


def action_package(s: SlideContext) -> None:
    split(
        s,
        "An action package",
        [
            "No app: an `ActionPackage` in the `tgzr.edge.actions` group",
            "Shown on shots, only when the org has the `jobs` module",
            "`ctx.ask(Model)`: a dialog; `None` when cancelled",
            "`ActionResult`: `navigate`, `refresh_page`, `refresh_actions`, `notify`",
            'pyproject: `studio_farm = "studio_farm.actions:package"`',
        ],
        ACTION_PKG,
        caption="studio_farm/actions.py",
        size=25,
        left_w=560,
    )


ACTION_PACKAGE_NOTES = """
An **action package** adds actions without being an app: an `ActionPackage(name, actions=[...],
client_api=">=3.2,<4")` named by an entry point in the `tgzr.edge.actions` group
(`[project.entry-points."tgzr.edge.actions"] studio_farm = "studio_farm.actions:package"`). It goes
through the plugin report like apps: a wrong client API, an object that is not an `ActionPackage` or
a taken name refuses it, shown on Manage's Plugins page. An app contributes the same way with
`@app.action(id, title=..., ...)`; an action's full id is `<provider>.<id>`.

The `@action` decorator takes the metadata (title, icon, tooltip, group, order), the matching
(`contexts`, `item`, `entity_types`, `selection`, `modules`, `when`, `enabled`) and `widget=True` for
a self-rendering action. Here the action shows in every Entity Browser context, for shots only, and
is hidden when the org lacks the `jobs` module.

**`ActionCtx`** carries `app` (the app context: `session`, `entity`, `agent`, `host`...), `context`,
`item` and `selection`; `await ctx.ask(Model, title=..., values=...)` opens a dialog and returns the
validated model or `None`; `with ctx.progress(title, total) as p: p.update(done)` shows a spinner
notification. Blocking org calls go through `run.io_bound`.

**`ActionResult`** tells the client what to do next: `navigate(url)`, `refresh_page()`,
`refresh_actions()` (the first three also take `notify=`) or `notify(text, type)`. `RenderForm`,
`submit` and the names are an example, close to the one in the `tgzr-nice-app` skill.
"""

# -- 10. dialogs and tests -----------------------------------------------------------------

DIALOG = """
from typing import Annotated
from pydantic import BaseModel, Field
from tgzr.libs.nice.controls.pydantic_ui import UI, SliderField

class RenderForm(BaseModel):
    camera: Annotated[str, UI(label="Camera")] = "main"
    frames: Annotated[int, SliderField.Options(step=10),
                      Field(ge=1, le=500)] = 100
    draft: bool = True

# in a test: ask() is answered, no dialog opens
result = await run_action(
    manager, "studio_farm.submit_render",
    context="entity_browser.detail_pane", item=ref,
    answers={RenderForm: RenderForm(frames=50)})
"""


def dialogs(s: SlideContext) -> None:
    split(
        s,
        "Dialogs from models, actions in tests",
        [
            "`ctx.ask` opens a `PydanticDialog` for the model",
            "Fields from types: text, numbers, bool, enums, dates, lists",
            "Options in `Annotated`: `UI(...)` or `<Field>.Options(...)`",
            "Validation stays in the model; errors show on each field",
            "Same conventions as `DccUI.ask` in a DCC (V3-D53)",
            "`run_action(...)` runs an action, `answers` fill the dialogs",
        ],
        DIALOG,
        caption="a form, and a test",
        size=25,
        left_w=600,
    )


DIALOGS_NOTES = """
Actions ask the user with **pydantic_ui** (`tgzr.libs.nice.controls.pydantic_ui`), the tgzr NiceGUI
library that builds forms, cards, tables and dialogs from pydantic models. `ctx.ask(Model,
title=..., values=..., submit_label=...)` opens a `PydanticDialog` prefilled with `values` (or the
model's defaults), awaits it and returns a new validated model, or `None` when the user cancelled.

A `FieldFactory` picks a field UI per type: str, numbers, bool, Enum and Literal, dates, lists, nested
models, lists of models (a table with dialogs), JSON as a fallback. Options go in `Annotated`:
`UI(label=...)` for any field, or a typed `<FieldUI>.Options(...)` such as `SliderField.Options`,
which also selects that field UI. Pydantic's `title`, `description`, bounds and `examples` are used
too, and errors show on their field. The same field conventions are used by `DccUI.ask` (V3-D53), so
a form written for an action reads the same in Blender.

**Tests:** `run_action(manager, full_id, context=..., item=..., selection=..., answers=...)` from
`tgzr.edge.nice_client.actions` runs an action with `ask` answered from `answers` (a `None` answer is
a cancel; a missing one raises), and returns its `ActionResult`. `NiceAppManager(report,
action_packages=[package])` binds a package without an entry point. `ctx.progress` shows nothing in
tests.
"""

# -- 11. errors, switches, extensions ------------------------------------------------------


def isolation(s: SlideContext) -> None:
    concept(
        s,
        "Errors, switches and extensions",
        subtitle="A broken action never breaks a page; the hub lists and installs them",
        used=[
            'A failing action shows **"Submit render failed"**; the page stays',
            "Manage > **Actions**: every action, its places, its errors",
            "Switch an action **off** for you, on every machine",
            "The hub lists action and service packages as **Extensions**",
            "Get an extension like an app; restart to use it",
        ],
        built=[
            "Errors in `when`, `enabled`, `render`: hidden or marked",
            "Each error logged and counted per action (`ActionStats`)",
            "Switches: the `manage/actions` user document",
            "Hub kind `extension`: listed only with hub data (V3-D59)",
            "Catalog reader 3: `[actions]`, `[action_contexts]`",
        ],
        dev=[
            "`hub-data sync` writes `[actions]` and `[action_contexts]`",
            "`hub-data check` fails when they drift from the code",
            'Store page: "Adds: ..." with the apps offering the place',
            'Host apps: "Offers a place for actions" and who fills it',
        ],
    )


ISOLATION_NOTES = """
**Errors are isolated** (V3-D58): an exception in `when` or `enabled` hides or marks the action, one
in a widget's `render` marks it, and a failing `execute` shows `"<title> failed"` as a notification.
Nothing propagates to the host's page. Each error is logged and counted per action
(`ActionRegistry.record_error`, `ActionStats`) and shown on Manage's **Actions** page, which lists
every action, its provider and the contexts it targets. Each user can switch actions off there; the
switches are the `manage/actions` user document, so they follow the user to other machines. An
org-wide switch was left for later.

**Extensions in the hub** (V3-D59): a package with a `tgzr.edge.actions` or `tgzr.edge.services`
entry point and no app is the hub kind `extension`. Like org modules and reactors, it is listed only
when its publisher wrote hub data, since a library can hold a service package as a side part. Once
listed it installs on the desktop like an app: a user package in the overlay lock, then a restart.

Hub data gains `[actions."<provider>.<id>"]` (title, contexts) and
`[action_contexts."<app>.<name>"]` (title, kind, item, selection), written from the code by
`hub-data sync` and compared with it by `hub-data check`, as `[services]` is. The catalog reader went
to version 3 so cached entries are read again. The store page's Actions section shows, for a
provider, each action with the apps whose contexts match ("For apps not in the hub" otherwise), and
for a host, each context with the packages adding actions to it.
"""

SLIDES = [
    Slide(title="Extending apps", render=divider, steps=2, notes=DIVIDER_NOTES),
    Slide(title="Two ways to extend an app", render=extend_map, steps=3, notes=MAP_NOTES),
    Slide(title="Typed services between apps", render=services, steps=3, notes=SERVICES_NOTES),
    Slide(title="A contract, a provider, a consumer", render=services_code, steps=2, notes=SERVICES_CODE_NOTES),
    Slide(title="One mechanism, every runtime", render=runtimes, steps=3, notes=RUNTIMES_NOTES),
    Slide(title="A service package", render=service_package, steps=2, notes=SERVICE_PACKAGE_NOTES),
    Slide(title="Actions and action contexts", render=actions, steps=3, notes=ACTIONS_NOTES),
    Slide(title="A host app offers places", render=host_code, steps=2, notes=HOST_NOTES),
    Slide(title="An action package", render=action_package, steps=2, notes=ACTION_PACKAGE_NOTES),
    Slide(title="Dialogs from models, actions in tests", render=dialogs, steps=2, notes=DIALOGS_NOTES),
    Slide(title="Errors, switches and extensions", render=isolation, steps=3, notes=ISOLATION_NOTES),
]
