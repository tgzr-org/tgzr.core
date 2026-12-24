"""TGZR for Devs & TDs: write Python, publish a package, every member gets it.

What it says: apps, org modules and Blender plugins are ordinary Python packages;
a native app's packages are declared along the production tree and its environment
built once, then reused; events are a public API, and reactors act on them exactly once.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from ...deck import Slide, SlideContext, Story
from ..kit import chips, cover, journey, line, listing, tagline, try_it, versus


def welcome(s: SlideContext) -> None:
    cover(s, "TGZR for Devs & TDs", "Ship tools, not install guides.", [".terminal", "code", "puzzle"])


def packages(s: SlideContext) -> None:
    s.title("It is just Python")
    journey(
        s,
        [
            ("code", "Write an app, a module or a Blender plugin"),
            ("folder", "Package it, like any Python package"),
            ("app", "Publish it: the hub lists it"),
            ("group", "Members get it in one click"),
        ],
    )
    with s.box(260, 700, 1400, 70, step=5, interactive=False).classes(
        "flex justify-center flex-wrap content-start gap-[0.8cqw]"
    ):
        chips(s, ["pyproject.toml", "entry points", "wheels", "uv", "pydantic", "NiceGUI"], size=24)
    tagline(s, "No custom format, no installer to write: standard Python packaging.", step=5)


# -- environments along the tree -------------------------------------------------------

LAYERS = (  # where, what it adds, step
    ("Project Forest", "studio-tools 2.x", 1),
    ("Shot 010", "+ fx-lib", 2),
    ("Task: Lighting", "studio-tools == 2.3", 3),
)


def environments(s: SlideContext) -> None:
    s.title("Environments that just work")
    for i, (where, what, step) in enumerate(LAYERS):
        with (
            s.box(200 + i * 80, 250 + i * 130, 760, 100, step=step, interactive=False)
            .classes("tgzr-drawer relative rounded-borders flex items-center justify-between no-wrap")
            .style(f"padding: 0 {s.size(28)}")
        ):
            line(s, where, 28, "font-bold")
            line(s, what, 26).classes("font-mono")
    s.art(
        '<path d="M1080 450 H1180 M1162 436 L1180 450 L1162 464" stroke="currentColor" stroke-width="4" '
        'fill="none" opacity="0.5"/>',
        step=4,
    )
    with (
        s.box(1220, 330, 500, 240, step=4, interactive=False)
        .classes("rounded-borders flex flex-col justify-center gap-[0.6cqw]")
        .style(f"padding: {s.size(28)}; border: 3px solid var(--q-accent)")
    ):
        line(s, "Blender's environment", 30, "font-bold")
        line(s, "studio-tools 2.3, fx-lib", 24, "font-mono opacity-80")
        line(s, "built once, then reused", 24, "opacity-80")
    tagline(s, "Requirements follow the production tree: add, pin or remove where it matters.", step=4)


# -- events and reactors -----------------------------------------------------------------


def reactors(s: SlideContext) -> None:
    s.title("React to anything")
    journey(
        s,
        [
            ("check", "A task is done"),
            ("bell", "An event, versioned"),
            (".terminal", "Your reactor"),
            ("server", "Your action"),
        ],
        y=250,
    )
    listing(
        s,
        [
            ("history", "Each event handled exactly once, with retries"),
            ("code", "Events have JSON Schemas; a typed API and live streams"),
        ],
        x=360,
        y=640,
        w=1300,
        size=30,
        first_step=5,
    )


def compare(s: SlideContext) -> None:
    s.title("What changes for you")
    versus(
        s,
        [
            ("Install guides on a wiki", "A package, listed on the hub"),
            ("It works on my machine", "Packages set once, on the production tree"),
            ("Cron jobs and polling", "React to events, exactly once"),
            ("Patch every workstation", "Publish once: every member gets it"),
        ],
    )


def end(s: SlideContext) -> None:
    try_it(s, "Build on TGZR")
    with s.box(960, 700, 800, 60, interactive=False).classes("flex items-center gap-[0.8cqw] opacity-70"):
        ui.icon("auto_awesome").style(f"font-size: {s.size(28)}")
        line(s, "Packages ship skills for coding agents too.", 24, "italic")


STORY = Story(
    id="devs",
    title="TGZR for Devs & TDs",
    tagline="Write Python, publish a package: every member gets the right tools",
    audience=["developers", "TDs"],
    minutes=4,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR for Devs & TDs",
            render=welcome,
            steps=2,
            notes="For pipeline developers and technical directors: the people who build the tools.",
        ),
        Slide(
            title="It is just Python",
            render=packages,
            steps=5,
            notes="Desktop apps (NiceApps), org modules and Blender plugins are ordinary Python packages, found "
            "through entry points. A small hub data file describes them in the hub.",
        ),
        Slide(
            title="Environments that just work",
            render=environments,
            steps=4,
            notes="Each entity of the tree can add, pin or remove the packages of a native app (Blender...), in "
            "its settings. The environment is built once and reused by every task asking for the same packages.",
        ),
        Slide(
            title="React to anything",
            render=reactors,
            steps=6,
            notes="Events are a public API: versioned, with committed JSON Schemas. Reactors are processes that "
            "react to them: they sign in as services, keep a checkpoint, retry failures, and apply each event once.",
        ),
        Slide(title="What changes for you", render=compare, steps=4, notes="Before and after."),
        Slide(
            title="Build on TGZR",
            render=end,
            notes="tgzr.org. And the packages ship agent skills: coding agents know how to build on TGZR.",
        ),
    ],
)
