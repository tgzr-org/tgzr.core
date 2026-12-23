"""TGZR Tech Overview: how TGZR works, on one schema.

The introduction builds the schema: Alice's workstation, Bob's, and the Cloud. Alice's TGZR
appears, connects with her TGZRid to an org, then Bob joins it. Each chapter then frames a
part of the same schema: what an org contains, what TGZR contains and where it gets it, what
Alice and Bob share through the org, and automation with reactors. Hovering or clicking a
part shows its connections (:mod:`.schema`); the parts are in :mod:`.world`.
"""

from __future__ import annotations

from pathlib import Path

from ...deck import Slide, SlideContext, Story
from ..kit import cover, try_it
from .schema import Step, World, scene_slide
from .world import LINKS, PARTS, TOP, inner

WORLD = World(PARTS, LINKS)
ALL = (20.0, 20.0, 1880.0, 1040.0)  # the whole world

CH1 = "1 · The big picture"
CH2 = "2 · Inside the org"
CH3 = "3 · Inside TGZR"
CH4 = "4 · What Alice and Bob share"
CH5 = "5 · Automation"

BASE = (*TOP, "indexes")
ORG_VIEW = (*BASE, *inner("org"))
WITH_INDEXES = (*BASE, *inner("org", "indexes"))
ALICE_VIEW = (*WITH_INDEXES, *inner("a"))
SHARED_VIEW = (*ALICE_VIEW, *inner("b"))


def _cover(s: SlideContext) -> None:
    cover(
        s,
        "TGZR Tech Overview",
        "How TGZR works: two workstations, one org, and the cloud",
        ["person", "cloud", "person"],
    )


def _end(s: SlideContext) -> None:
    try_it(s)


def scene(title: str, chapter: str, steps: list[Step], notes: str, outline: str = "") -> Slide:
    return scene_slide(WORLD, title, steps, notes=notes, chapter=chapter, outline=outline)


# -- 1. the big picture --------------------------------------------------------------------

INTRO = scene(
    "Two workstations and a cloud",
    CH1,
    [
        Step(show=("cloud", "a_ws", "b_ws"), camera=ALL, say="Alice's workstation, Bob's, and **the cloud**."),
        Step(
            show=("a_person", "a_tgzr"),
            links=[("a_person", "a_tgzr")],
            say="Alice installs **TGZR**, the desktop: one executable.",
        ),
        Step(show=("tgzrid",), links=[("a_tgzr", "tgzrid")], say="She signs in with her **TGZRid**..."),
        Step(
            show=("org",),
            links=[("a_tgzr", "org"), ("org", "tgzrid")],
            say="...and her TGZR connects to her **org**, which checks who she is.",
        ),
        Step(
            show=("b_person", "b_tgzr"),
            links=[("b_person", "b_tgzr")],
            say="Bob installs TGZR on his workstation...",
        ),
        Step(
            links=[("b_tgzr", "tgzrid"), ("b_tgzr", "org")],
            say="...signs in with his TGZRid, and joins **the same org**: that is where they work together.",
        ),
        Step(
            show=("indexes",),
            links=[("org", "indexes")],
            say="The code comes from **package indexes**, in the cloud too.",
        ),
    ],
    """
The schema of the whole story, built step by step. It stays on every slide: each chapter
frames a part of it.

1. Two **workstations**, Alice's and Bob's, and the **cloud**.
2. Alice installs **TGZR**: one executable for Linux or Windows, the desktop.
3. She signs in with her **TGZRid**: one account for every org she belongs to. The sign-in happens in
   her usual browser.
4. Her TGZR connects to her **org**: one service per organization (a studio, a project, a community).
   The org checks the tokens TGZRid issued: it knows who is calling.
5. Bob installs TGZR on his workstation.
6. He signs in with his own TGZRid and connects to the **same org**. Alice and Bob never talk to each
   other directly: everything they share goes through the org.
7. The **package indexes** hold the code: the org's modules and the members' apps.

Hover or click any part: its connections appear with their labels, and the bar at the bottom says
what it is.
""",
)

# -- 2. inside the org ---------------------------------------------------------------------

ORG_PARTS = scene(
    "What an org contains",
    CH2,
    [
        Step(
            show=(*BASE, "org_api", "org_modules", "org_log", "org_proj"),
            camera="org",
            links=[
                ("org_api", "org_modules"),
                ("org_modules", "org_log"),
                ("org_log", "org_proj"),
                ("org_proj", "org_api"),
            ],
            say="Every change goes through the **API** to a **module**, becomes an **event**, and feeds the "
            "**projections** that queries read.",
        ),
        Step(
            show=("org_members", "org_entities", "org_access", "org_reactions"),
            links=[
                ("org_api", "org_access"),
                ("org_members", "org_access"),
                ("org_entities", "org_access"),
                ("org_log", "org_reactions"),
            ],
            say="**Who** is in the org, **what** it works on, **who may do what**, and what happens automatically.",
        ),
        Step(
            show=("org_settings", "org_envs", "org_apps", "org_publishers"),
            links=[
                ("org_settings", "org_entities"),
                ("org_envs", "org_entities"),
                ("org_modules", "org_apps"),
                ("org_publishers", "org_modules"),
            ],
            say="What the members **share**: settings, environments, the apps they get, and where code may come from.",
        ),
    ],
    """
The org is one Python service per organization, shipped as a Docker image. Inside:

1. **The core.** The **API** takes commands (writes) and queries (reads) over HTTP, and streams events
   live. A command goes to a **module**: Python code adding a feature under a namespace (entities,
   tasks, messages...). The module records what happened as an **event** in the **event log**,
   append-only: the history of everything. **Projections** build tables from the events, for the
   queries; they can be rebuilt from the log.
2. **People and the tree.** **Members** are in groups; machines are services with a credential the
   org issues. **Entities** are the typed tree (projects, episodes, shots, tasks). **Access** says who may
   see or change what, granted on entities and inherited down the tree, checked on every call.
   **Reactions** are module code run once per event.
3. **What members share.** **Settings** and **environments** are set on any level of the tree,
   cascading down. **App requirements** are the apps the modules ask every member's TGZR to
   install. **Trusted publishers** say where code may come from.
""",
)

ORG_FLOW = scene(
    "One change, start to finish",
    CH2,
    [
        Step(show=ORG_VIEW, camera="org", open="org_api", say="Alice's client sends a **command**: rename a shot."),
        Step(open="org_access", say="The org checks that Alice **may** change this shot."),
        Step(open="org_modules", say="The **entities** module checks the change and records it..."),
        Step(open="org_log", say="...as an **event** in the log, kept for good."),
        Step(open="org_proj", say="**Projections** update their tables: the next query sees the new name."),
        Step(
            open="org_reactions", say="**Reactions** run once for the event, and every connected client gets it live."
        ),
    ],
    """
One command, followed through the org. Each step opens a part: its connections appear.

1. Alice renames a shot in the Entity Browser: her client sends the command
   `entities.Entity.rename` to the **API**, with her token.
2. **Access**: the command needs a permission on that entity; the org checks Alice's relations
   (the groups she is in, what was granted on the shot or above it).
3. The **entities module** loads the shot (its events), checks the change, and returns a new event.
4. The event is appended to the **log**, with Alice as its actor and the time. Nothing is ever
   overwritten: the history is the data.
5. The **projections** read the new event and update their tables: queries (the tree, a search)
   see the new name at once.
6. **Reactions** of other modules run once for it; the event also goes out on the live stream:
   Bob's Entity Browser shows the new name without a reload.
""",
    outline="One change, start to finish",
)

ORG_CODE = scene(
    "Where the org's code comes from",
    CH2,
    [
        Step(
            show=WITH_INDEXES,
            camera=(50, 60, 1350, 500),
            open="org_publishers",
            say="The org trusts **publishers**, each tied to package indexes.",
        ),
        Step(open="idx_tgzr", say="TGZR publishes **the platform** on its index..."),
        Step(
            open="idx_studio",
            say="...a studio publishes its **own modules and apps** on its own. Nothing else gets in.",
        ),
    ],
    """
Code reaches an org and its members only from **trusted publishers**.

1. The org's operator lists the publishers the org trusts, each with its package indexes
   (standard Python indexes). A module declares its publisher; the org checks that every module
   came from that publisher's index.
2. **TGZR's index** holds the platform: the org, the desktop, the built-in apps, Blender support.
3. A **studio's index** holds its own modules, apps and plugins. The org also tells its members'
   desktops which indexes they accept: a desktop refuses to build from any other, and says which
   publisher was refused.
""",
)

# -- 3. inside TGZR ------------------------------------------------------------------------

TGZR_PARTS = scene(
    "What TGZR contains",
    CH3,
    [
        Step(
            show=(*WITH_INDEXES, "a_window", "a_client"),
            camera="a_ws",
            links=[("a_person", "a_window"), ("a_client", "a_window")],
            say="A **window** showing each org's **client** and its apps: TGZR connects to several orgs.",
        ),
        Step(
            show=("a_agent", "a_envs", "a_home"),
            links=[("a_window", "a_agent"), ("a_agent", "a_client"), ("a_agent", "a_envs"), ("a_agent", "a_home")],
            say="Underneath, a **local agent**: Alice's tokens, the environments, the org clients.",
        ),
        Step(
            show=("a_dcc",),
            links=[("a_agent", "a_dcc")],
            say="It also launches **Blender** and scripts, in the environment of the shot Alice works on.",
        ),
    ],
    """
TGZR on Alice's workstation: one executable, several parts.

1. The **window**, showing each org's **client**: TGZR connects to several orgs. Each org has its
   own client process with its own apps (Hub, Entity Browser, Home Screen, Messages...), built with
   NiceGUI.
2. The **local agent**, a small service for Alice alone: it signs her in and keeps her tokens (in the
   system keyring), builds the right Python **environments**, and starts the org clients.
   Her **home folder** keeps the orgs, the apps' files and settings, and the agent's state.
3. The agent also launches **Blender** and Python scripts in the context of an entity: the right
   environment, talking to the org as Alice.
""",
)

TGZR_GETS = scene(
    "How TGZR gets its apps",
    CH3,
    [
        Step(
            show=ALICE_VIEW,
            camera=(30, 30, 1370, 1030),
            links=[("a_agent", "tgzrid")],
            focus=("a_agent", "tgzrid", "a_person"),
            say="The agent signs Alice in with her **TGZRid** and keeps her tokens.",
        ),
        Step(
            links=[("org_modules", "org_apps"), ("org_apps", "a_agent")],
            focus=("org_modules", "org_apps", "a_agent"),
            say="The org's modules name the **apps** every member gets.",
        ),
        Step(
            links=[("a_agent", "indexes"), ("org_publishers", "a_agent")],
            focus=("a_agent", "idx_tgzr", "idx_studio", "indexes", "org_publishers"),
            say="The agent gets those packages, **only from the indexes the org accepts**...",
        ),
        Step(
            links=[("a_agent", "a_envs"), ("a_agent", "a_client"), ("a_client", "a_window")],
            focus=("a_agent", "a_envs", "a_client", "a_window"),
            say="...builds the right environment, and starts the **org client** in it.",
        ),
        Step(
            links=[("a_client", "org_api")],
            say="The client works with the org as Alice: **commands, queries, live events**.",
        ),
    ],
    """
Nothing in TGZR is configured by hand: the org says what its members get.

1. The agent signs Alice in to the org with her **TGZRid** (in her browser) and keeps the tokens:
   the apps never see her password nor her refresh token.
2. The org's **modules** declare the apps their members need (app requirements). The org works
   out the exact packages and versions.
3. The agent installs those packages from the **package indexes**, checking first that every index
   is one the org accepts.
4. It builds the right environment and starts the **org client** in it, shown in the window.
5. The client talks to the org as Alice: commands, queries, and live events. With the **Hub** app,
   Alice can add more apps on top of the org's, from the same trusted indexes.
""",
)

# -- 4. what Alice and Bob share -----------------------------------------------------------

SHARE_ENTITIES = scene(
    "Entities: the same tree for everyone",
    CH4,
    [
        Step(
            show=SHARED_VIEW,
            camera=ALL,
            links=[("org_entities", "a_client"), ("org_entities", "b_client")],
            focus=("org_entities", "a_client", "b_client"),
            say="Alice and Bob browse **the same tree** of projects, shots and tasks.",
        ),
        Step(
            links=[("org_entities", "org_access")],
            open="org_access",
            say="Each one sees what their **access** allows, granted down the tree.",
        ),
        Step(
            links=[("a_client", "org_api"), ("b_client", "org_api")],
            focus=("a_client", "org_api", "b_client", "org_log"),
            say="When Alice renames a shot, Bob's client gets the event **live**.",
        ),
    ],
    """
The org is where Alice and Bob meet: what one changes, the other sees.

1. **Entities**: the projects, episodes, shots and tasks are in the org, not on a workstation. Both
   clients show the same tree, and every app (Entity Browser, tasks, messages) works on it.
2. **Access**: what each one sees and may change comes from relations granted on the entities and
   inherited down the tree. Bob may manage his episode and only view the others.
3. **Live**: every change is an event, streamed to the connected clients. Alice renames a shot;
   Bob's Entity Browser shows the new name at once.
""",
    outline="Shared: entities",
)

SHARE_SETTINGS = scene(
    "Settings: cascading down the tree",
    CH4,
    [
        Step(
            show=SHARED_VIEW,
            camera=ALL,
            links=[("org_settings", "org_entities")],
            focus=("org_settings", "org_entities"),
            say="A setting is set on the org, a project or a shot, and **cascades** down the tree.",
        ),
        Step(
            links=[("org_settings", "a_client"), ("org_settings", "b_client")],
            focus=("org_settings", "a_client", "b_client"),
            say="Alice's and Bob's apps read **the same effective values**...",
        ),
        Step(
            links=[("org_settings", "a_dcc"), ("org_settings", "b_dcc")],
            focus=("org_settings", "a_dcc", "b_dcc"),
            say="...and so do their DCCs and scripts: same frame rate, same color space.",
        ),
    ],
    """
**Settings** are values the modules declare: a frame rate, a color space, storage roots...

1. A manager sets them on the org root, on a project, or on a shot, and the values
   cascade down the tree: a shot inherits its project's values unless it sets its own. The org can
   say where each effective value comes from.
2. Alice's and Bob's apps read the effective values of their current context: the same shot gives
   the same values.
3. Blender and scripts read them too, through the same API: a shot renders at the same frame rate
   on every workstation.
""",
    outline="Shared: settings",
)

SHARE_ENVS = scene(
    "Environments: the same packages everywhere",
    CH4,
    [
        Step(
            show=SHARED_VIEW,
            camera=ALL,
            links=[("org_envs", "org_entities")],
            focus=("org_envs", "org_entities"),
            say="A TD adds packages to a shot's **environment**: the org resolves them into a **lock**.",
        ),
        Step(
            links=[("org_envs", "a_agent"), ("org_envs", "b_agent")],
            focus=("org_envs", "a_agent", "b_agent"),
            say="Alice's and Bob's agents get **the same lock** for that shot...",
        ),
        Step(
            links=[("a_agent", "a_envs"), ("b_agent", "b_envs"), ("a_envs", "b_envs")],
            focus=("a_agent", "a_envs", "b_agent", "b_envs"),
            say="...and build **the same environment**, named by its lock hash.",
        ),
        Step(
            links=[("a_agent", "a_dcc"), ("b_agent", "b_dcc"), ("a_envs", "a_dcc"), ("b_envs", "b_dcc")],
            focus=("a_agent", "a_envs", "a_dcc", "b_agent", "b_envs", "b_dcc"),
            say="Blender opens with **the same plugins and versions** for both.",
        ),
    ],
    """
**Environments** make every workstation run the same code for the same work.

1. A TD sets an environment spec on an entity: packages to add, override, constrain or remove,
   inherited down the tree. The org resolves the spec into a **lock**: every package, every version.
2. When Alice or Bob opens a task, their agent asks the org for that context's lock: the same one.
3. The agent builds the environment once and names it by the **lock hash**: the same lock gives the
   same environment, on any computer.
4. Blender (or a script) starts in it: the same plugins, the same versions, for both. A show can pin
   another version without touching the others.
""",
    outline="Shared: environments",
)

# -- 5. automation -------------------------------------------------------------------------

AUTO_REACTIONS = scene(
    "Reactions: automation inside the org",
    CH5,
    [
        Step(show=ORG_VIEW, camera="org", open="org_reactions", say="A module **reacts** to events..."),
        Step(
            links=[("org_log", "org_reactions"), ("org_reactions", "org_modules")],
            focus=("org_log", "org_reactions", "org_modules"),
            say="...runs once for each matching event, and sends its own commands.",
        ),
    ],
    """
**Reactions** are automation written in a module, running inside the org.

1. A module declares which events it reacts to.
2. The org runs the reaction once for each matching event, in order, and the reaction sends the
   module's own commands. An event that keeps failing is parked as a **dead letter** for an admin
   to retry once the cause is fixed.
""",
)

AUTO_REACTORS = scene(
    "Reactors: automation beside the org",
    CH5,
    [
        Step(
            show=(*ORG_VIEW, "reactors", "reactor_rules"),
            camera=(400, -72, 1490, 672),
            links=[("reactor_rules", "org_api")],
            focus=("reactors", "reactor_rules", "org_api"),
            say="A **reactor** is a process beside the org: it follows the events and calls commands.",
        ),
        Step(
            links=[("org_members", "reactors")],
            focus=("org_members", "reactors", "reactor_rules"),
            say="It signs in as a **service**, with a credential the org issues.",
        ),
        Step(
            show=("reactor_kitsu", "kitsu"),
            links=[("reactor_kitsu", "org_api"), ("reactor_kitsu", "kitsu")],
            focus=("reactor_kitsu", "kitsu", "org_api"),
            say="Other tools connect the same way: a **Kitsu** sync reactor, for example, that you would write.",
        ),
    ],
    """
**Reactors** are automation outside the org: your own processes, deployed where you want.

1. A reactor follows the org's events (a live stream) and calls its commands like any client. The
   reactor toolkit gives each call an idempotency key: after a crash, an event is applied once.
   The reference reactor creates an onboarding task for each new member and triages new tasks.
2. It signs in as a **service**: the org issues its credential, and grants it relations like a member's.
3. A reactor can also talk to other tools. **Kitsu** is an example: a reactor you would write could
   push task changes to Kitsu and turn Kitsu changes into org commands. TGZR does not ship it.
""",
)

WHOLE = scene(
    "The whole picture",
    "",
    [Step(show=(*SHARED_VIEW, *inner("reactors"), "kitsu"), camera=ALL)],
    """
Everything on one schema: hover or click any part to see its connections and what it is.

Two workstations with TGZR, one org in the cloud, TGZRid for signing in, package indexes for the
code, reactors beside the org. Everything Alice and Bob share goes through the org.
""",
)

STORY = Story(
    id="overview",
    title="TGZR Tech Overview",
    tagline="How TGZR works, on one schema: the desktop, the org, the cloud, automation",
    audience=["everyone", "developers", "TDs", "IT"],
    minutes=15,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR Tech Overview",
            render=_cover,
            steps=2,
            notes="How TGZR works, on one schema that grows slide after slide: two workstations, one org, "
            "the cloud. Hover or click any part of the schema to see its connections.",
        ),
        INTRO,
        ORG_PARTS,
        ORG_FLOW,
        ORG_CODE,
        TGZR_PARTS,
        TGZR_GETS,
        SHARE_ENTITIES,
        SHARE_SETTINGS,
        SHARE_ENVS,
        AUTO_REACTIONS,
        AUTO_REACTORS,
        WHOLE,
        Slide(title="Try it today", render=_end, notes="tgzr.org: sign up, download TGZR, and you are in."),
    ],
)
