"""The overview's world: every part of the schema and every link between them.

One 1920 x 1080 world: the Cloud at the top (TGZRid, the package indexes, the org, the
reactors and an external service), Alice's workstation at the bottom left, Bob's at the bottom
right. Slides show some of the parts and frame some of the world (:mod:`.schema`).
"""

from __future__ import annotations

from .schema import Link, Part

__all__ = ["LINKS", "PARTS", "TOP", "inner", "workstation_ids"]


def _org() -> list[Part]:
    cols = (440, 680, 920, 1160)
    rows = (150, 290, 430)
    w, h = 200, 100

    def box(id: str, col: int, row: int, label: str, icon: str, sub: str, info: str) -> Part:
        return Part(id, label, cols[col], rows[row], w, h, icon=icon, sub=sub, info=info)

    return [
        Part(
            "org",
            "The org",
            420,
            80,
            960,
            460,
            kind="group",
            icon=".org",
            sub="one service per organization",
            info="One Python service per organization (a Docker image), with one event log in SQLite or "
            "PostgreSQL. Its members sign in with their TGZRid.",
            size=30,
        ),
        box(
            "org_api",
            1,
            0,
            "API",
            ".api",
            "commands, queries, events",
            "HTTP: commands (writes), queries (reads) and a live stream of events. The desktops, scripts, "
            "DCCs and reactors all use it.",
        ),
        box(
            "org_modules",
            2,
            0,
            "Modules",
            "puzzle",
            "built-in and installed",
            "Python packages adding features under a namespace: built-in ones (entities, access, settings, "
            "environments...) and installed ones (tasks, messages, jobs...).",
        ),
        box(
            "org_log",
            2,
            1,
            "Event log",
            ".log",
            "every change",
            "Every change is an event appended to one log, never edited: the history of everything. "
            "Personal data in it is encrypted per person.",
        ),
        box(
            "org_proj",
            1,
            1,
            "Projections",
            ".table",
            "tables from events",
            "Tables built from the events, for fast queries. They can be rebuilt from the log at any time.",
        ),
        box(
            "org_members",
            0,
            0,
            "Members",
            "group",
            "people, roles, services",
            "People with a membership and roles. Machines (reactors, farm hosts) are services with a "
            "credential the org issues.",
        ),
        box(
            "org_entities",
            1,
            2,
            "Entities",
            "tree",
            "the project tree",
            "The org's typed tree: projects, episodes, shots, tasks. Types are data, and modules extend them.",
        ),
        box(
            "org_access",
            0,
            1,
            "Access",
            "lock",
            "down the tree",
            "Who may see or change what: relations (viewer, manager...) granted on entities, inherited down "
            "the tree, checked on every command and query.",
        ),
        box(
            "org_reactions",
            3,
            2,
            "Reactions",
            ".bolt",
            "automation inside",
            "Module code run once for each matching event, sending the module's own commands: automation "
            "inside the org.",
        ),
        box(
            "org_settings",
            0,
            2,
            "Settings",
            ".sliders",
            "cascading",
            "Values set on the org root or on any entity, cascading down the tree: frame rate, color space, "
            "storage roots... Modules declare them.",
        ),
        box(
            "org_envs",
            2,
            2,
            "Environments",
            ".layers",
            "specs to locks",
            "Python package specs per entity, inherited down the tree. The org resolves them into a lock: "
            "the exact packages, the same for everyone.",
        ),
        box(
            "org_apps",
            3,
            0,
            "App requirements",
            "app",
            "what members get",
            "The apps the modules ask members' TGZR to install: the org works out the exact packages.",
        ),
        box(
            "org_publishers",
            3,
            1,
            "Trusted publishers",
            ".shield",
            "where code comes from",
            "The publishers the org trusts, each tied to package indexes. Modules come only from them, and "
            "desktops build only from the indexes the org accepts.",
        ),
    ]


def _cloud() -> list[Part]:
    return [
        Part("cloud", "Cloud", 30, 30, 1860, 540, kind="area", icon="cloud"),
        Part(
            "tgzrid",
            "TGZRid",
            70,
            90,
            300,
            150,
            icon=".idcard",
            sub="sign-in",
            info="One account for every org. Alice signs in through her browser; the orgs check the tokens it issues.",
            size=28,
        ),
        Part(
            "indexes",
            "Package indexes",
            70,
            280,
            300,
            260,
            kind="group",
            icon=".shelf",
            info="Standard Python package indexes: where the org's modules and the members' apps come from.",
            size=24,
        ),
        Part(
            "idx_tgzr",
            "TGZR index",
            90,
            345,
            260,
            85,
            icon="cube",
            sub="the platform",
            info="TGZR's own packages: the org, the desktop, the built-in apps, the Blender support.",
        ),
        Part(
            "idx_studio",
            "Studio index",
            90,
            445,
            260,
            85,
            icon="cube",
            sub="your packages",
            info="A studio's or a community's own modules, apps and plugins, published by a publisher the org trusts.",
        ),
        Part(
            "reactors",
            "Reactors",
            1430,
            80,
            420,
            270,
            kind="group",
            icon=".gear",
            sub="beside the org",
            info="External processes beside the org: they follow its events and call its commands, as "
            "services with a credential the org issues. Each event is applied once, even after a crash.",
            size=28,
        ),
        Part(
            "reactor_kitsu",
            "Kitsu sync",
            1450,
            250,
            380,
            85,
            icon=".gear",
            sub="an example",
            info="An example of a reactor you would write: it follows task events and updates Kitsu, and turns "
            "Kitsu changes into org commands.",
        ),
        Part(
            "reactor_rules",
            "Studio rules",
            1450,
            150,
            380,
            85,
            icon=".gear",
            sub="your reactors",
            info="Your organization's own rules as reactors, like the reference one: an onboarding task "
            "for each new member, triage of new tasks, a log of finished ones.",
        ),
        Part(
            "kitsu",
            "Kitsu",
            1430,
            390,
            420,
            150,
            icon=".service",
            sub="external service (example)",
            info="A production tracker outside TGZR, as an example. Only the reactor talks to it; the org "
            "never calls it.",
            size=26,
        ),
        *_org(),
    ]


def _workstation(p: str, name: str, ox: float) -> list[Part]:
    """Alice's (``a``) or Bob's (``b``) workstation, ``ox`` to the right."""
    return [
        Part(f"{p}_ws", f"{name}'s workstation", 30 + ox, 600, 900, 450, kind="area", icon=".workstation"),
        Part(
            f"{p}_person",
            name,
            60 + ox,
            700,
            120,
            170,
            kind="actor",
            icon="person",
            info=f"{name}, a member of the org: an artist, a TD, a production manager...",
            size=28,
        ),
        Part(
            f"{p}_tgzr",
            "TGZR",
            200 + ox,
            655,
            520,
            380,
            kind="group",
            icon=".desktop",
            sub="the desktop",
            info=f"The TGZR desktop on {name}'s computer: one executable that connects to several orgs: "
            "a window, a local agent, and one client per org.",
            size=30,
        ),
        Part(
            f"{p}_window",
            "Window",
            220 + ox,
            715,
            230,
            125,
            icon="window",
            sub="every org",
            info="The desktop's window: TGZR connects to several orgs, and the window shows each org's client.",
        ),
        Part(
            f"{p}_client",
            "Org client",
            470 + ox,
            715,
            230,
            125,
            icon="app",
            sub="the org's apps",
            info="One process per org, in that org's UI environment, with the org's apps: Hub, Entity "
            "Browser, Home Screen, Messages...",
        ),
        Part(
            f"{p}_agent",
            "Local agent",
            470 + ox,
            855,
            230,
            75,
            icon=".agent",
            sub="tokens, environments",
            info=f"A local service for {name}: signs in and keeps the tokens, builds environments, starts the "
            "org clients, launches DCCs and scripts in an entity's context.",
        ),
        Part(
            f"{p}_envs",
            "Environments",
            470 + ox,
            940,
            230,
            75,
            icon=".layers",
            sub="ready to run",
            info="Python environments the agent builds from what the org resolves: the right environment for "
            "each task, the same on every computer.",
        ),
        Part(
            f"{p}_home",
            "Home folder",
            220 + ox,
            855,
            230,
            160,
            icon="folder",
            info=f"{name}'s TGZR folder: the orgs, the apps' files and their settings (synced with the org), "
            "the agent's state.",
        ),
        Part(
            f"{p}_dcc",
            "Blender, scripts",
            750 + ox,
            715,
            160,
            300,
            icon="brush",
            sub="in a shot's context",
            info="Blender and Python scripts, started by the agent in the environment of the shot or task "
            f"{name} works on, talking to the org as {name}.",
        ),
    ]


PARTS: dict[str, Part] = {p.id: p for p in (*_cloud(), *_workstation("a", "Alice", 0), *_workstation("b", "Bob", 960))}

ORG_INNER = tuple(p for p in PARTS if p.startswith("org_"))
INDEXES = ("indexes", "idx_tgzr", "idx_studio")
REACTORS = ("reactors", "reactor_kitsu", "reactor_rules")


def workstation_ids(p: str) -> tuple[str, ...]:
    """The inner parts of a workstation's TGZR, and its DCCs."""
    return tuple(f"{p}_{n}" for n in ("window", "client", "agent", "envs", "home", "dcc"))


def inner(*names: str) -> tuple[str, ...]:
    """Groups of parts by name: ``org``, ``indexes``, ``reactors``, ``a``, ``b``."""
    groups = {"org": ORG_INNER, "indexes": INDEXES, "reactors": REACTORS}
    out: list[str] = []
    for n in names:
        out.extend(groups[n] if n in groups else workstation_ids(n))
    return tuple(out)


TOP = ("cloud", "a_ws", "b_ws", "a_person", "a_tgzr", "tgzrid", "org", "b_person", "b_tgzr")


def _ws_links(p: str, name: str) -> list[Link]:
    return [
        Link(f"{p}_person", f"{p}_tgzr", "uses"),
        Link(f"{p}_tgzr", "tgzrid", f"signs in as {name}", dashed=True),
        Link(f"{p}_tgzr", "org", "connects", both=True),
        Link(f"{p}_person", f"{p}_window", "works in"),
        Link(f"{p}_window", f"{p}_agent", "local API", both=True),
        Link(f"{p}_agent", "tgzrid", "sign-in, tokens", dashed=True),
        Link(f"{p}_agent", f"{p}_home", "state"),
        Link(f"{p}_agent", f"{p}_envs", "builds"),
        Link(f"{p}_agent", f"{p}_client", "starts"),
        Link(f"{p}_client", f"{p}_window", "shown in"),
        Link(f"{p}_client", f"{p}_home", "app settings"),
        Link("org_apps", f"{p}_agent", "the apps"),
        Link(f"{p}_agent", "indexes", "packages", dashed=True),
        Link("org_publishers", f"{p}_agent", "accepted indexes", dashed=True),
        Link(f"{p}_client", "org_api", "commands, queries, events", both=True),
        Link(f"{p}_agent", f"{p}_dcc", "launches"),
        Link(f"{p}_dcc", "org_api", f"as {name}", dashed=True),
        Link("org_entities", f"{p}_client", "the same tree"),
        Link("org_settings", f"{p}_client", "effective values"),
        Link("org_settings", f"{p}_dcc", "effective values"),
        Link("org_envs", f"{p}_agent", "a shot's environment"),
        Link(f"{p}_envs", f"{p}_dcc", "runs in"),
    ]


LINKS: list[Link] = [
    Link("org", "tgzrid", "checks the tokens", dashed=True),
    Link("org_api", "tgzrid", "checks the tokens", dashed=True),
    Link("org_api", "org_access", "checks every call"),
    Link("org_api", "org_modules", "commands"),
    Link("org_modules", "org_log", "events"),
    Link("org_log", "org_proj", "projected"),
    Link("org_proj", "org_api", "queries"),
    Link("org_log", "org_reactions", "each event once"),
    Link("org_reactions", "org_modules", "commands"),
    Link("org_members", "org_access", "roles, groups"),
    Link("org_entities", "org_access", "relations"),
    Link("org_settings", "org_entities", "cascading"),
    Link("org_envs", "org_entities", "inherited"),
    Link("org_modules", "org_apps", "declare"),
    Link("org_publishers", "org_modules", "trusted code only"),
    Link("org_publishers", "idx_tgzr", "platform", dashed=True),
    Link("org_publishers", "idx_studio", "your publisher", dashed=True),
    Link("org", "indexes", "modules", dashed=True),
    Link("a_envs", "b_envs", "the same environment", dashed=True, both=True),
    *_ws_links("a", "Alice"),
    *_ws_links("b", "Bob"),
    Link("reactors", "org", "events in, commands out", both=True),
    Link("reactor_kitsu", "org_api", "task events, commands", both=True),
    Link("reactor_rules", "org_api", "events, commands", both=True),
    Link("org_members", "reactors", "service credentials", dashed=True),
    Link("reactor_kitsu", "kitsu", "its API", both=True),
]
