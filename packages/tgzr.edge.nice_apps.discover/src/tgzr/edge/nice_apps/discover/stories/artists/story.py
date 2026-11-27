"""TGZR for Artists: a day with TGZR, from the morning to the delivery.

What it says: you pick your task and everything follows (Blender opens with the right
version and the task's tools), messages with @ and # bring people and work to you,
your setup follows you on every computer, and the apps are yours to choose.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from ...deck import Slide, SlideContext, Story
from ..kit import TAG_CSS, card, cover, journey, listing, tagline, try_it, versus, window_with_panel


def welcome(s: SlideContext) -> None:
    cover(s, "TGZR for Artists", "Less hunting, more making.", ["person", ".palette", "brush"])


def morning(s: SlideContext) -> None:
    s.title("Your morning")
    journey(
        s,
        [
            ("laptop", "Open TGZR"),
            ("bell", "See what is new for you"),
            ("tree", "Pick your task"),
            ("cube", "Blender opens, ready"),
        ],
    )
    tagline(s, "No paths to remember, no versions to check: pick the task, the rest follows.", step=5)


def in_blender(s: SlideContext) -> None:
    s.title("Your task, inside Blender")
    window_with_panel(
        s,
        "Blender",
        "cube",
        "TGZR",
        [("check", "Your task"), ("link", "Open in TGZR"), ("tree", "Switch task")],
    )
    tagline(s, "The right Blender, with your task's tools. Your file remembers its task.", step=3)


def messages(s: SlideContext) -> None:
    s.title("Talk about the work, right on the work")
    ui.add_css(TAG_CSS)
    s.symbol("person", 260, 300, 120)
    s.text("Max", 200, 440, 240, size=30, align="center", classes="font-bold")
    s.text("supervisor", 200, 482, 240, size=22, align="center", classes="opacity-70")
    s.symbol("person", 1540, 300, 120)
    s.text("Ana", 1480, 440, 240, size=30, align="center", classes="font-bold")
    s.text("you", 1480, 482, 240, size=22, align="center", classes="opacity-70")
    card(s, 500, 250, 920, "{@Ana} can you push the tail a bit on {#Shot 020}?", icon="chat", arrow="east", step=2)
    card(s, 500, 350, 920, "Done {@Max}: {#Shot 020} v3 is up", icon="chat", arrow="west", step=3)
    card(s, 500, 450, 920, "{@animation} dailies at 4pm", icon="bell", arrow="east", step=4)
    s.text(
        "Click a #tag: it becomes your task. Click an @name: you know who to ask.",
        160,
        640,
        1600,
        size=34,
        step=5,
        align="center",
    )
    tagline(s, "Mentions, notifications and read receipts, live, with a desktop alert.", step=5, y=760)


def yours(s: SlideContext) -> None:
    s.title("Your setup, everywhere")
    listing(
        s,
        [
            ("app", "Add apps from the hub in one click"),
            ("window", "Your home screen: your widgets, your shortcuts"),
            ("laptop", "Your settings and your theme follow you to every computer"),
            ("group", "All your teams and communities in one window"),
        ],
        x=260,
        y=250,
        w=1400,
        gap=130,
    )
    tagline(s, "A new computer? Sign in: you are home.", step=5)


def compare(s: SlideContext) -> None:
    s.title("What changes for you")
    versus(
        s,
        [
            ("Which Blender version again?", "The right version, already set"),
            ("Where is the latest file?", "Pick the task: everything follows"),
            ("Paths pasted in chats", "@ and # links you click"),
            ("Set up every new computer", "Sign in: your setup is there"),
        ],
    )


def end(s: SlideContext) -> None:
    try_it(s, "Make more, hunt less")


STORY = Story(
    id="artists",
    title="TGZR for Artists",
    tagline="Pick your task: the right tools, the right files, the right people follow",
    audience=["artists"],
    minutes=4,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR for Artists",
            render=welcome,
            steps=2,
            notes="For anyone who makes the images: animators, modelers, lighters, designers. "
            "TGZR takes the hunting out of the day.",
        ),
        Slide(
            title="Your morning",
            render=morning,
            steps=5,
            notes="Open TGZR: badges tell you what is new (messages, tasks). Pick your task in the context picker "
            "or the Entity Browser. Open Blender from there: it starts in that task's context.",
        ),
        Slide(
            title="Your task, inside Blender",
            render=in_blender,
            steps=3,
            notes="TGZR picks the Blender version the task asks for and installs the task's tools in it, without "
            "touching what Blender ships. A TGZR menu shows your task, opens TGZR, switches task. Saved files "
            "remember their task; if a file needs other tools, TGZR offers to restart Blender with them.",
        ),
        Slide(
            title="Talk about the work, right on the work",
            render=messages,
            steps=5,
            notes="The Messages app: @ mentions people and teams, # mentions shots and tasks; one click on a "
            "#tag makes it your context. Unread counts update live, with desktop notifications and read receipts.",
        ),
        Slide(
            title="Your setup, everywhere",
            render=yours,
            steps=5,
            notes="The hub is your app store. Your home screen and your settings are kept by your organization "
            "and synced to your other computers.",
        ),
        Slide(
            title="What changes for you",
            render=compare,
            steps=4,
            notes="Before and after, in the artist's words.",
        ),
        Slide(title="Make more, hunt less", render=end, notes="tgzr.org: sign up, download, and you are in."),
    ],
)
