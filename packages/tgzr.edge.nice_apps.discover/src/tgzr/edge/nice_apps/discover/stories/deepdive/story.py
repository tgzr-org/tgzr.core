"""TGZR Tech Deep Dive: every concept, from installing TGZR down to the event store.

Nine chapters, from what users see to what runs underneath. Each concept says how it is used,
how it is built, and how developers use it; the speaker notes (N) carry the details. The
chapters are modules (``ch1`` ... ``ch9``), each a ``SLIDES`` list; the parts they share are in
:mod:`.dkit`.
"""

from __future__ import annotations

from pathlib import Path

from ...deck import Slide, SlideContext, Story
from ..kit import line, try_it
from . import ch1, ch2, ch3, ch4, ch5, ch6, ch7, ch8, ch9
from .dkit import Edge, Node, diagram, points

CHAPTERS = (ch1, ch2, ch3, ch4, ch5, ch6, ch7, ch8, ch9)


def welcome(s: SlideContext) -> None:
    s.logo(860, 120, 200)
    s.title("TGZR Tech Deep Dive", y=380, size=88)
    s.text(
        "Every concept, from installing TGZR down to the event store: how it is used, how it is built, "
        "how you build on it.",
        260,
        510,
        1400,
        size=36,
        align="center",
        classes="opacity-80",
    )
    s.symbol(".dive", 900, 660, 120, step=2)


def system_map(s: SlideContext) -> None:
    s.title("The whole system, on one slide")
    nodes = [
        Node(
            "desktop",
            "TGZR desktop",
            200,
            320,
            360,
            110,
            icon="window",
            sub="tgzr executable",
            info="The `tgzr` executable: one window with a rail of orgs. Each org runs its own client process "
            "(a NiceGUI app server) showing the apps of that org.",
        ),
        Node(
            "agent",
            "Local agent",
            200,
            560,
            360,
            110,
            icon="laptop",
            sub="per user, per machine",
            info="A small local service: signs in and keeps tokens (token broker), builds Python environments "
            "by lock hash, launches DCCs and scripts in an entity's context.",
            step=2,
        ),
        Node(
            "dcc",
            "DCCs and scripts",
            200,
            800,
            360,
            100,
            icon="brush",
            sub="Blender, tgzr run",
            info="Blender (first DCC) and plain Python scripts, started by the agent in the environment of "
            "the entity being worked on, talking to the org as the user.",
            step=2,
        ),
        Node(
            "idp",
            "Identity provider",
            780,
            195,
            360,
            90,
            icon="key",
            sub="OIDC",
            info="Any OIDC provider: people sign in with PKCE; machines (reactors, "
            "farm hosts) use credentials the org issues.",
            step=3,
        ),
        Node(
            "org",
            "The org",
            780,
            450,
            360,
            150,
            icon="server",
            sub="one Python service",
            info="One service per organization: modules (event-sourced domain code), one event log in SQLite "
            "or PostgreSQL, projections, permissions, an HTTP API with SSE. Runs in Docker.",
            accent=True,
            step=1,
        ),
        Node(
            "index",
            "Package indexes",
            780,
            800,
            360,
            100,
            icon="cube",
            sub="PEP 503 / 691",
            info="Standard Python package indexes: TGZR's beta index, your studio's. The hub lists what they "
            "hold; the org trusts some publishers for its modules.",
            step=4,
        ),
        Node(
            "reactors",
            "Reactors",
            1360,
            320,
            360,
            110,
            icon="spark",
            sub="beside the org",
            info="External processes following the org's events (SSE) and calling its commands, exactly once "
            "per event, signed in as services.",
            step=5,
        ),
        Node(
            "farm",
            "Farm hosts",
            1360,
            560,
            360,
            110,
            icon="building",
            sub="jobs, Deadline",
            info="Render or batch nodes running jobs: each job carries an org-signed token acting for its "
            "submitter on that job only.",
            step=5,
        ),
        Node(
            "other",
            "Other orgs",
            1360,
            800,
            360,
            100,
            icon="link",
            sub="org links",
            info="Orgs collaborate through org links: one org acts in another as an org, for a shared project.",
            step=6,
        ),
    ]
    edges = [
        Edge("desktop", "org", "commands, queries, SSE"),
        Edge("desktop", "agent", "local API", step=2, both=True),
        Edge("agent", "dcc", "launches", step=2),
        Edge("desktop", "idp", "sign in", step=3, dashed=True),
        Edge("org", "idp", "verifies tokens", step=3, dashed=True),
        Edge("desktop", "index", "apps", step=4, dashed=True),
        Edge("org", "index", "modules", step=4, dashed=True),
        Edge("reactors", "org", "events / commands", step=5, both=True),
        Edge("farm", "org", "job progress", step=5),
        Edge("other", "org", "org link", step=6, both=True),
    ]
    diagram(s, nodes, edges)
    s.text("Hover a box for what it is.", 160, 945, 1600, size=22, align="center", classes="opacity-60", step=6)


def reading(s: SlideContext) -> None:
    s.title("How to read this deck")
    points(
        s,
        [
            "**Nine chapters**, from what users see to what runs underneath: each one starts with its map.",
            "Each concept has a slide in three columns: **how it is used**, **how it is built**, "
            "**for developers**. Code slides show the real APIs.",
            "**Hover** the boxes of a diagram: each one explains itself.",
            "Press **N** for the speaker notes and the outline: the notes carry the details, the outline "
            "jumps to any chapter.",
            "Only what TGZR does today is here; the decisions (`V3-Dnn`) are named for those who want the why.",
        ],
        y=260,
        x=260,
        w=1400,
        size=34,
        each_step=True,
    )


def end(s: SlideContext) -> None:
    try_it(s, "Build on TGZR")
    with s.box(960, 700, 800, 60, interactive=False).classes("flex items-center gap-[0.8cqw] opacity-70"):
        line(s, "Every package ships agent skills: coding agents know TGZR too.", 24, "italic")


STORY = Story(
    id="deepdive",
    title="TGZR Tech Deep Dive",
    tagline="Every concept in detail, from the desktop down to the event store",
    audience=["developers", "TDs", "IT"],
    minutes=90,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR Tech Deep Dive",
            render=welcome,
            steps=2,
            notes="A long technical tour for developers, TDs and IT: what each part of TGZR is, how it works "
            "inside, and how to build on it. About 90 minutes presented; read alone, take your time.",
        ),
        Slide(
            title="The whole system",
            render=system_map,
            steps=6,
            notes="The org is the center: one Python service per organization, with its event log. The desktop "
            "talks to it as the signed-in user; the local agent builds environments and launches DCCs and "
            "scripts; reactors and farm hosts are machines acting through credentials the org issues; package "
            "indexes hold the apps and the modules; org links connect organizations.",
        ),
        Slide(
            title="How to read this deck",
            render=reading,
            steps=5,
            notes="Navigation: arrows or clicks; N opens the notes and the outline beside the slide.",
        ),
        *(slide for chapter in CHAPTERS for slide in chapter.SLIDES),
        Slide(
            title="Build on TGZR",
            render=end,
            notes="tgzr.org. The packages ship agent skills, so coding agents can build on TGZR too.",
        ),
    ],
)
