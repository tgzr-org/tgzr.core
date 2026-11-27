"""TGZR for Indie Projects: a small team, friends, a community: big-studio tools, for free.

What it says: start in minutes and for free, open your organization to your
community, everyone gets the same apps, and the project can grow without
changing tools.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from ...deck import Slide, SlideContext, Story
from ..kit import TAG_CSS, card, cover, journey, line, listing, tagline, try_it, versus


def welcome(s: SlideContext) -> None:
    cover(s, "TGZR for Indie Projects", "Big-studio tools, for a small team.", [".rocket", "group", "gift"])


def start(s: SlideContext) -> None:
    s.title("Start in minutes")
    journey(
        s,
        [
            ("person", "Sign up"),
            ("download", "Download"),
            ("laptop", "Double-click"),
            ("group", "Invite your friends"),
        ],
    )
    tagline(s, "Completely free to use. Open source.", step=5)


def community(s: SlideContext) -> None:
    s.title("Open your project to your community")
    s.symbol("globe", 200, 280, 300)
    listing(
        s,
        [
            ("open", "Open membership: anyone can join"),
            ("app", "Every member gets the project's apps, automatically"),
            ("chat", "Messages, mentions, tasks: all in the same window"),
        ],
        x=600,
        y=270,
        w=1160,
        size=32,
        gap=120,
    )
    ui.add_css(TAG_CSS)
    card(s, 600, 680, 900, "{@playtesters} the {#Level 3} playtest starts at 8pm!", icon="bell", step=4, size=28)


def grow(s: SlideContext) -> None:
    s.title("Grow without changing tools")
    journey(
        s,
        [
            (".rocket", "A project and a few tasks"),
            ("tree", "Add the kinds of work you need"),
            ("app", "Add apps from the hub"),
            ("link", "Team up with other organizations"),
        ],
    )
    tagline(s, "From a weekend jam to a real production, on the same platform.", step=5)


def yours(s: SlideContext) -> None:
    s.title("Make it yours")
    listing(
        s,
        [
            ("brush", "Themes and branding, installed like apps"),
            ("window", "A home screen for each member"),
            ("code", "Build your own apps in Python, share them on the hub"),
        ],
        x=260,
        y=260,
        w=1400,
        gap=140,
    )
    with s.box(260, 760, 1400, 60, step=4, interactive=False).classes("flex items-center gap-[0.8cqw] opacity-70"):
        s.icon("spark", 36)
        line(s, "Like this presentation: it is a TGZR app.", 26, "italic")


def compare(s: SlideContext) -> None:
    s.title("What changes for you")
    versus(
        s,
        [
            ("A chat, a drive, a tracker, a wiki...", "One window"),
            ("Paid seats per tool", "Completely free to use"),
            ("Help each newcomer set up", "They join, they get the apps"),
            ("Outgrow your tools", "Grow with the same platform"),
        ],
    )


def end(s: SlideContext) -> None:
    try_it(s, "Start your project today")


STORY = Story(
    id="indie",
    title="TGZR for Indie Projects",
    tagline="Small teams, friends and communities: big-studio tools, for free",
    audience=["indie", "communities"],
    minutes=3,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR for Indie Projects",
            render=welcome,
            steps=2,
            notes="For short films, game projects, student teams, clubs and communities.",
        ),
        Slide(
            title="Start in minutes",
            render=start,
            steps=5,
            notes="Sign up on tgzr.org, download, double-click, invite your friends. Completely free to use.",
        ),
        Slide(
            title="Open your project to your community",
            render=community,
            steps=4,
            notes="An organization can be open: anyone with a verified email can join. The community module gives "
            "every member the same apps. Messages, mentions and tasks come with it.",
        ),
        Slide(
            title="Grow without changing tools",
            render=grow,
            steps=5,
            notes="Start small, add the kinds of work you need, add apps, and work with other organizations "
            "when the project grows.",
        ),
        Slide(
            title="Make it yours",
            render=yours,
            steps=4,
            notes="Themes and brandings are packages, like apps. Members arrange their home screen. "
            "Apps are Python: build your own and share them on the hub.",
        ),
        Slide(title="What changes for you", render=compare, steps=4, notes="Before and after."),
        Slide(title="Start your project today", render=end, notes="tgzr.org: sign up, download, and you are in."),
    ],
)
