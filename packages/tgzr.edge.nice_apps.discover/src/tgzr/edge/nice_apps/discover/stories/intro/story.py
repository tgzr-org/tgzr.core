"""Discover TGZR: a five minute introduction, not technical, for everyone.

What it says: TGZR is a world for people and communities (not only studios),
one window for your apps, people and work, connected to your tools and
services; it is completely free to use and open source; and you can build
anything with it (this deck is a TGZR app).

Layout: everything stays inside x 160-1760, y 90-990 of the 1920 x 1080 frame.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from ...deck import FRAME_W, Slide, SlideContext, Story
from ..kit import TAG_CSS, card, line, tagline, try_it, window_with_panel

# -- 1 -------------------------------------------------------------------------


def welcome(s: SlideContext) -> None:
    s.logo(830, 110, 260)
    s.title("Your world, in one window", y=420, size=80)
    s.text("Apps, people and work, together.", 0, 535, FRAME_W, size=40, align="center", classes="opacity-80")
    for i, (symbol, label) in enumerate((("person", "an artist"), ("group", "a community"), ("building", "a studio"))):
        x = 560 + i * 300
        s.symbol(symbol, x + 60, 680, 120, step=2)
        s.text(label, x, 820, 240, size=32, step=2, align="center")


# -- 2 -------------------------------------------------------------------------


def pain(s: SlideContext) -> None:
    s.title("Sound familiar?")
    items = (
        ("folder", "final_v3_REALLY_final", 220, 280, -3),
        ("chat", "Which version is the right one?", 980, 260, 2),
        ("lock", "Who can see this?", 240, 620, 2),
        ("code", "It works on my machine...", 990, 600, -2),
    )
    for step, (symbol, label, x, y, angle) in enumerate(items, start=1):
        with (
            s.box(x, y, 720, 200, step=step, interactive=False)
            .classes("flex items-center no-wrap gap-[1.5cqw]")
            .style(f"transform: rotate({angle}deg)")
        ):
            s.icon(symbol, 110)
            line(s, label, 34, "font-medium")


# -- 3: the home screen ------------------------------------------------------------

HOME_APPS = (
    ("chat", "Messages"),
    ("tree", "Browser"),
    ("chart", "Planning"),
    ("brush", "Review"),
    ("history", "Activity"),
    ("folder", "Files"),
    ("app", "Hub"),
    ("spark", "Discover"),
)


def meet(s: SlideContext) -> None:
    s.title("Meet TGZR")
    # The home screen app, in a window: the header (org, navigation, you), the dock, the screens.
    with s.box(410, 220, 1100, 560, interactive=False).classes(
        "rounded-borders overflow-hidden flex flex-col border border-current/40"
    ):
        with (
            ui.element("div")
            .classes("tgzr-chrome relative grid grid-cols-3 items-center w-full")
            .style(f"padding: {s.size(10)} {s.size(20)}")
        ):
            line(s, "My org / Home", 22, "font-medium")
            with ui.row().classes("justify-center no-wrap gap-[2cqw]"):
                for icon in ("arrow_back_ios", "radio_button_unchecked", "crop_square"):
                    ui.icon(icon).style(f"font-size: {s.size(26)}")
            with ui.row().classes("justify-end"):
                ui.element("div").classes("rounded-full bg-accent").style(f"width: {s.size(36)}; height: {s.size(36)}")
        with ui.column().classes("w-full grow items-center gap-[1cqw]").style(f"padding: {s.size(20)}"):
            with (
                ui.row()
                .classes("tgzr-drawer relative rounded-borders w-full items-center justify-between no-wrap")
                .style(f"padding: {s.size(12)} {s.size(24)}")
            ):
                ui.icon("help_outline").style(f"font-size: {s.size(34)}")
                line(s, "10:42", 40, "font-bold")
                ui.icon("settings").style(f"font-size: {s.size(34)}")
            with ui.row().classes("items-center gap-[0.5cqw]"):
                ui.element("div").classes("rounded-full bg-accent").style(f"width: {s.size(28)}; height: {s.size(10)}")
                for _ in range(2):
                    ui.element("div").classes("rounded-full bg-grey-6").style(
                        f"width: {s.size(10)}; height: {s.size(10)}"
                    )
            with ui.element("div").classes("grid grid-cols-4 w-full gap-[1cqw]"):
                for i, (symbol, name) in enumerate(HOME_APPS):
                    with s.reveal(
                        ui.column()
                        .classes("tgzr-drawer relative rounded-borders items-center gap-[0.3cqw]")
                        .style(f"padding: {s.size(12)}"),
                        2 + i // 4,
                    ):
                        s.icon(symbol, 64)
                        line(s, name, 22)
    tagline(s, "One app on your computer: your apps, your people and your work, in one place.", step=4)


# -- 4 (interactive) -------------------------------------------------------------

HUB = (
    ("chat", "Messages"),
    ("tree", "Browser"),
    ("chart", "Planning"),
    ("brush", "Review"),
)


def apps(s: SlideContext) -> None:
    s.title("Apps in one click")
    s.text("The hub", 200, 230, 600, size=32, classes="opacity-70")
    s.text("Your window", 1040, 230, 600, size=32, classes="opacity-70")
    s.symbol("window", 1040, 290, 680)
    with s.box(1080, 380, 600, 300).classes("flex flex-wrap content-start gap-[1.5cqw]"):
        installed = ui.row().classes("gap-[1.5cqw]").mark("intro-installed")
    added: set[str] = set()

    def get(symbol: str, button: ui.button) -> None:
        if symbol in added:
            return
        added.add(symbol)
        button.props("icon=check").set_text("Added")
        with installed:
            s.icon(symbol, 110)

    with s.box(200, 290, 680, 560).classes("flex flex-col gap-[1cqw]"):
        for symbol, name in HUB:
            with (
                ui.row()
                .classes("items-center no-wrap gap-[1.5cqw] tgzr-drawer relative rounded-borders w-full")
                .style(f"padding: {s.size(14)}")
            ):
                s.icon(symbol, 70)
                line(s, name, 32, "grow")
                button = (
                    ui.button("Get")
                    .props("unelevated color=accent")
                    .style(f"font-size: {s.size(22)}")
                    .mark(f"intro-get-{symbol}")
                )
                button.on_click(lambda _e=None, symbol=symbol, button=button: get(symbol, button))
    s.text("Try it: click Get.", 200, 880, 680, size=28, classes="opacity-60")


# -- 5 (interactive) -------------------------------------------------------------

WORK = {
    "Forest › Shot 010 › Animation": ("brush", "Animation tools", "the rig of the shot"),
    "Forest › Shot 020 › Lighting": ("spark", "Lighting tools", "the lights of the sequence"),
    "Club › Poster › Design": ("app", "Design tools", "the club's fonts and logos"),
}


def context(s: SlideContext) -> None:
    s.title("The right tools, in the right place")
    s.text("Pick what you work on:", 200, 240, 700, size=32, classes="opacity-70")
    with s.box(1040, 270, 680, 500, interactive=False).classes(
        "tgzr-drawer relative rounded-borders flex flex-col items-center justify-center gap-[1.2cqw]"
    ):
        tools_icon = ui.element("div")
        tools = line(s, "", 40, "font-bold").mark("intro-tools")
        detail = line(s, "", 28, "opacity-80")
        line(s, "at the right versions, ready to use", 24, "opacity-60")
    rows: dict[str, ui.row] = {}

    def pick(name: str) -> None:
        symbol, title, what = WORK[name]
        tools.set_text(title)
        detail.set_text(f"with {what}")
        tools_icon.clear()
        with tools_icon:
            s.icon(symbol, 120)
        for other, row in rows.items():
            if other == name:
                row.classes("bg-accent text-white")
            else:
                row.classes(remove="bg-accent text-white")

    with s.box(200, 300, 760, 460).classes("flex flex-col gap-[1cqw]"):
        for name in WORK:
            with (
                ui.row()
                .classes("items-center no-wrap gap-[1cqw] rounded-borders w-full cursor-pointer px-[1cqw]")
                .on("click", lambda _e=None, name=name: pick(name))
                .mark(f"intro-work-{name.split(' › ')[-1]}") as row
            ):
                ui.icon("chevron_right")
                line(s, name, 32).style(f"padding: {s.size(10)} 0")
            rows[name] = row
    pick(next(iter(WORK)))
    tagline(s, "Everyone gets what they need, after one dead simple double-click install.", step=2)


# -- 6 and 7: TGZR inside your tools, your services inside TGZR --------------------------


def inside(s: SlideContext) -> None:
    s.title("Inside your tools")
    window_with_panel(
        s,
        "Your 3D software",
        "cube",
        "TGZR",
        [("check", "Your context"), ("check", "Your tasks"), ("check", "Your org's tools")],
    )
    tagline(s, "TGZR comes with you into the software you already use. Blender is one of them.", step=3)


def connected(s: SlideContext) -> None:
    s.title("Connected")
    window_with_panel(
        s,
        "TGZR",
        ".plug",
        "Your services",
        [("folder", "Storage"), ("chart", "Tracker"), ("server", "Renderfarm")],
    )
    tagline(s, "TGZR brings the services to you. Kitsu is one of them.", step=3)


# -- 8: messages and notifications, back and forth, with tags ---------------------------

RELAY = (("Ana", "animation"), ("Ben", "lighting"), ("Chloé", "production"))
# (step, x, y, direction, icon, message): Ana and Ben talk back and forth, then Ben tells production.
EXCHANGES = (
    (2, 420, 240, "east", "bell", "{@Ben} {#Shot 010} ready for lighting"),
    (3, 420, 330, "west", "chat", "{@Ana} the hand pops at frame 42"),
    (4, 420, 420, "east", "bell", "Fixed, {@Ben}: {#Shot 010} v2"),
    (5, 1070, 330, "east", "bell", "{@production} {#Shot 010} is lit"),
)
TAGS = (("@Ana", "a person"), ("@production", "a team"), ("#Shot 010", "the work itself"))


def history(s: SlideContext) -> None:
    s.title("Nothing gets lost")
    ui.add_css(TAG_CSS)  # the legend's tags
    for i, (name, job) in enumerate(RELAY):
        x = 270 + i * 650
        s.symbol("person", x, 290, 120)
        s.text(name, x - 60, 430, 240, size=30, align="center", classes="font-bold")
        s.text(job, x - 60, 472, 240, size=22, align="center", classes="opacity-70")
    for step, x, y, direction, icon, message in EXCHANGES:
        card(s, x, y, 480, message, icon=icon, step=step, arrow=direction, size=22)
    with s.box(160, 590, 1600, 70, step=6, interactive=False).classes(
        "flex items-center justify-center no-wrap gap-[2.5cqw]"
    ):
        for tag, what in TAGS:
            with ui.row().classes("items-center no-wrap gap-[0.6cqw]"):
                ui.html(f'<span class="deck-tag">{tag}</span>', sanitize=False).style(f"font-size: {s.size(30)}")
                line(s, what, 28, "opacity-80")
    s.text(
        "Tag people, teams and the work itself: the right people are notified, and can answer.",
        160,
        685,
        1600,
        size=32,
        step=6,
        align="center",
    )
    s.symbol("history", 470, 810, 70, step=7)
    s.text("Every message and every change is kept: who did what, and when.", 560, 825, 1000, size=30, step=7)


# -- 9 -------------------------------------------------------------------------


def communities(s: SlideContext) -> None:
    s.title("Join communities. Start your own.")
    s.symbol("globe", 260, 320, 360)
    s.symbol("window", 860, 250, 800)
    orgs = (("bg-positive", "Your studio"), ("bg-accent", "A Blender club"), ("bg-secondary", "Your friends"))
    for i, (color, name) in enumerate(orgs):
        with s.box(900, 350 + i * 130, 700, 100, step=i + 1, interactive=False).classes(
            "flex items-center no-wrap gap-[1.5cqw]"
        ):
            ui.element("div").classes(f"{color} rounded-borders opacity-80").style(
                f"width: {s.size(80)}; height: {s.size(80)}"
            )
            line(s, name, 34)
    tagline(s, "An organization for each of your worlds: many organizations, one window.", step=4)


# -- 10 ------------------------------------------------------------------------


def anything(s: SlideContext) -> None:
    s.title("Build anything")
    s.text(
        "Projects, shots and tasks are only the start.", 0, 200, FRAME_W, size=38, align="center", classes="opacity-80"
    )
    s.symbol("puzzle", 260, 380, 300)
    with s.box(660, 400, 1000, 260, step=2, interactive=False).classes("flex flex-wrap content-start gap-[1.2cqw]"):
        for idea in ("A club's events", "A school's courses", "A game mod community", "Your own apps", "Your own data"):
            line(s, idea, 28, "rounded-full border border-current/30").style(f"padding: {s.size(10)} {s.size(24)}")
    # a side note
    s.symbol("spark", 1150, 850, 36, step=3, classes="opacity-60")
    s.text("By the way, this presentation is a TGZR app.", 1196, 852, 570, size=24, step=3, classes="italic opacity-60")


# -- 11 ------------------------------------------------------------------------


def free(s: SlideContext) -> None:
    s.title("Free")
    s.symbol("gift", 500, 280, 300)
    s.symbol("open", 1120, 280, 300)
    s.text("Completely free to use", 0, 680, FRAME_W, size=56, align="center", classes="font-bold")
    s.text("Open source (GPL-3.0)", 0, 790, FRAME_W, size=36, step=2, align="center", classes="opacity-80")


# -- 12 ------------------------------------------------------------------------


def install(s: SlideContext) -> None:
    try_it(s)


STORY = Story(
    id="intro",
    title="Discover TGZR",
    tagline="Your world, in one window: what TGZR is, in five minutes",
    audience=["everyone"],
    minutes=5,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="Your world, in one window",
            render=welcome,
            steps=2,
            notes="TGZR is for anyone who makes things with others: an artist on their own, "
            "a community, a studio. One window brings your apps, your people and your work together.",
        ),
        Slide(
            title="Sound familiar?",
            render=pain,
            steps=4,
            notes="Ask the room. Files named final_final, chats to find the right version, "
            "not knowing who can see what, and tools that only work on one computer.",
        ),
        Slide(
            title="Meet TGZR",
            render=meet,
            steps=4,
            notes="One desktop app. Its home screen: the header to move around, a dock with what you always "
            "want at hand, and your apps.",
        ),
        Slide(
            title="Apps in one click",
            render=apps,
            notes="Interactive: click Get. The hub lists the apps; one click adds an app to your window, "
            "and it follows you to your other computers.",
        ),
        Slide(
            title="The right tools, in the right place",
            render=context,
            steps=2,
            notes="Interactive: pick a line. What you work on decides which tools you get, "
            "at the versions that work: installing TGZR is a double-click, the rest follows.",
        ),
        Slide(
            title="Inside your tools",
            render=inside,
            steps=3,
            notes="TGZR comes into the software you use (Blender is one example) "
            "with your context, your tasks and your organization's tools.",
        ),
        Slide(
            title="Connected",
            render=connected,
            steps=3,
            notes="And the other way around: your storage, your tracker, your license server come into TGZR. "
            "Kitsu is one of them.",
        ),
        Slide(
            title="Nothing gets lost",
            render=history,
            steps=7,
            notes="Ana finishes: Ben is notified. Ben finds a problem and answers her; she fixes it and tells him. "
            "Ben finishes: the production team knows. Tag a person (@Ana), a team (@production) or the work "
            "itself (#Shot 010): the right people are notified. Nobody chases anybody, and every message and "
            "change is kept: who did what, and when.",
        ),
        Slide(
            title="Join communities. Start your own.",
            render=communities,
            steps=4,
            notes="An organization can be a studio, a club, a group of friends. Some are open: anyone can join. "
            "All your organizations sit in one window.",
        ),
        Slide(
            title="Build anything",
            render=anything,
            steps=3,
            notes="TGZR is a platform: apps and data of your own, for any kind of work. "
            "Then, in passing: this very presentation is a TGZR app.",
        ),
        Slide(
            title="Free",
            render=free,
            steps=2,
            notes="Completely free to use. And open source.",
        ),
        Slide(
            title="Try it today",
            render=install,
            notes="tgzr.org (or the QR code): sign up, download, and you are in. Thank the room, take questions.",
        ),
    ],
)
