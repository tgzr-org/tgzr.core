"""TGZR for Production Managers: the production in one place, people in the loop.

What it says: the production is a tree you shape, access is given once and flows
down, tasks are assigned and followed on a board, messages reach people or whole
teams with read receipts, partners join safely, and every change is kept.
"""

from __future__ import annotations

from pathlib import Path

from nicegui import ui

from ...deck import Slide, SlideContext, Story
from ..kit import TAG_CSS, card, chips, cover, line, listing, tagline, try_it, versus


def welcome(s: SlideContext) -> None:
    cover(s, "TGZR for Production Managers", "See everything. Chase no one.", [".board", "group", "chart"])


# -- the production as a tree ------------------------------------------------------

TREE = (  # name, x, y, step
    ("Forest", 1180, 230, 1),
    ("Episode 1", 960, 400, 2),
    ("Episode 2", 1400, 400, 2),
    ("Shot 010", 840, 570, 3),
    ("Shot 020", 1080, 570, 3),
    ("Animation", 840, 740, 4),
    ("Lighting", 1080, 740, 4),
)
LINKS = (  # from, to (centers), step
    ((1280, 300), (1060, 400), 2),
    ((1280, 300), (1500, 400), 2),
    ((1060, 470), (940, 570), 3),
    ((1060, 470), (1180, 570), 3),
    ((940, 640), (940, 740), 4),
    ((940, 640), (1180, 740), 4),
)


def tree(s: SlideContext, *, grow: bool = True) -> None:
    """The production tree; ``grow``: one level per step."""
    for (x1, y1), (x2, y2), step in LINKS:
        s.art(
            f'<path d="M{x1} {y1} L{x2} {y2}" stroke="currentColor" stroke-width="3" opacity="0.4"/>',
            step=step if grow else 1,
        )
    for name, x, y, step in TREE:
        with s.box(x, y, 200, 70, step=step if grow else 1, interactive=False).classes(
            "tgzr-drawer relative rounded-borders flex items-center justify-center"
        ):
            line(s, name, 26)


def ring(s: SlideContext, names: set[str], step: int) -> None:
    """Outline these tiles of the tree from ``step``."""
    for name, x, y, _ in TREE:
        if name in names:
            s.box(x - 8, y - 8, 216, 86, step=step, interactive=False).classes("rounded-borders").style(
                "border: 4px solid var(--q-accent)"
            )


def production(s: SlideContext) -> None:
    s.title("Your production, your shape")
    listing(
        s,
        [
            ("tree", "A project, its episodes, shots and tasks"),
            ("puzzle", "Add the kinds of work you need"),
            ("app", "Every app follows what people work on"),
        ],
        x=200,
        y=280,
        w=600,
        size=30,
        gap=150,
    )
    tree(s)


def access(s: SlideContext) -> None:
    s.title("Give access once")
    tree(s, grow=False)
    s.text("Leo is a viewer of Episode 2: he sees it.", 200, 280, 560, size=32)
    s.text("Ana is an editor of Shot 010:", 200, 400, 560, size=32, step=2)
    s.text("her access flows down to everything inside.", 200, 450, 560, size=32, step=2, classes="font-bold")
    with s.box(200, 600, 600, 140, step=3, interactive=False).classes("flex flex-wrap content-start gap-[0.8cqw]"):
        chips(s, ["viewer", "contributor", "editor", "manager", "owner"], size=24)
    ring(s, {"Episode 2"}, 1)
    ring(s, {"Shot 010", "Animation", "Lighting"}, 2)
    tagline(s, "Invite people by email. Remove someone: their access ends at once.", step=3)


# -- the task board (interactive) ----------------------------------------------------

COLUMNS = ("To do", "In progress", "Done")
TASKS = (
    ("Shot 010 · Animation", "Ana", 0),
    ("Shot 010 · Lighting", "Ben", 0),
    ("Shot 020 · Animation", "Ana", 1),
    ("Shot 020 · Layout", "Leo", 2),
)


def board(s: SlideContext) -> None:
    s.title("Tasks, on one board")
    lists: list[ui.column] = []
    with s.box(200, 220, 1520, 560).classes("flex no-wrap gap-[1.5cqw]"):
        for name in COLUMNS:
            with (
                ui.column()
                .classes("tgzr-drawer relative rounded-borders grow basis-0 gap-[0.8cqw]")
                .style(f"padding: {s.size(16)}")
            ):
                line(s, name, 28, "font-bold")
                lists.append(ui.column().classes("w-full gap-[0.8cqw]"))

    def forward(task: ui.element, where: list[int]) -> None:
        if where[0] < len(lists) - 1:
            where[0] += 1
            task.move(lists[where[0]])

    for title, who, column in TASKS:
        with lists[column]:
            with (
                ui.row()
                .classes(
                    "w-full items-center no-wrap gap-[0.6cqw] rounded-borders cursor-pointer border border-current/30"
                )
                .style(f"padding: {s.size(12)}")
                .mark(f"managers-task-{title}") as task
            ):
                ui.element("div").classes("rounded-full bg-accent shrink-0").style(
                    f"width: {s.size(34)}; height: {s.size(34)}"
                ).tooltip(who)
                line(s, title, 22)
            task.on("click", lambda _e=None, task=task, where=[column]: forward(task, where))
    s.text("Try it: click a task to move it along.", 200, 800, 1000, size=26, classes="opacity-60")
    tagline(s, "Assign, follow, complete. Someone leaves? Their open tasks come back to you.", step=2)


def teams(s: SlideContext) -> None:
    s.title("Reach people, or whole teams")
    ui.add_css(TAG_CSS)
    card(s, 360, 260, 1200, "{@lighting} {#Episode 2} reviews move to Friday", icon="chat", size=30)
    with s.box(360, 380, 1200, 60, step=2, interactive=False).classes("flex items-center no-wrap gap-[0.8cqw]"):
        s.icon("check", 44)
        line(s, "Read by 4 of 5", 28, "opacity-80")
    card(s, 360, 480, 1200, "{@Leo} {#Shot 020} layout is done", icon="bell", step=3, size=30)
    tagline(s, "Messages, mentions and read receipts: you know who knows.", step=3, y=700)


def partners(s: SlideContext) -> None:
    s.title("Work with partners, safely")
    for i, (color, name) in enumerate((("bg-positive", "Your studio"), ("bg-secondary", "Partner studio"))):
        with s.box(260 + i * 1080, 330, 320, 220, interactive=False).classes("flex flex-col items-center gap-[0.8cqw]"):
            ui.element("div").classes(f"{color} rounded-borders opacity-80").style(
                f"width: {s.size(120)}; height: {s.size(120)}"
            )
            line(s, name, 30)
    with s.box(760, 300, 400, 260, step=2, interactive=False).classes(
        "tgzr-drawer relative rounded-borders flex flex-col items-center justify-center gap-[0.8cqw]"
    ):
        ui.element("div").classes("bg-accent rounded-borders").style(f"width: {s.size(100)}; height: {s.size(100)}")
        line(s, "Forest · Episode 2", 28, "font-bold")
    s.art(
        '<path d="M600 430 H740 M1180 430 H1320" stroke="currentColor" stroke-width="4" opacity="0.5" '
        'stroke-dasharray="12 10"/>',
        step=2,
    )
    tagline(s, "A shared organization for the job: they see Episode 2, and nothing more.", step=3)


def compare(s: SlideContext) -> None:
    s.title("What changes for you")
    versus(
        s,
        [
            ("Spreadsheets out of date", "One board, always current"),
            ("Who has access to what?", "Given once, where it belongs"),
            ("Did they read my email?", "Read receipts"),
            ("Who changed this, and when?", "Every change is kept"),
        ],
    )


def end(s: SlideContext) -> None:
    try_it(s, "Run your production, not after it")


STORY = Story(
    id="managers",
    title="TGZR for Production Managers",
    tagline="The production in one place: people, access, tasks and messages",
    audience=["production managers", "supervisors"],
    minutes=4,
    symbols_dir=Path(__file__).parent / "symbols",
    slides=[
        Slide(
            title="TGZR for Production Managers",
            render=welcome,
            steps=2,
            notes="For producers, production managers and coordinators: the people who keep everything moving.",
        ),
        Slide(
            title="Your production, your shape",
            render=production,
            steps=4,
            notes="The organization holds the production as a tree: a project, its episodes, shots and tasks. "
            "You add the kinds of work you need. Apps follow the part of the tree people work on.",
        ),
        Slide(
            title="Give access once",
            render=access,
            steps=3,
            notes="Access is given on a branch and flows down to everything under it. Five relations, from viewer "
            "to owner. People are invited by email; removing someone ends their access at once.",
        ),
        Slide(
            title="Tasks, on one board",
            render=board,
            steps=2,
            notes="Interactive: click a task to move it to the next column. Tasks are assigned, followed and "
            "completed on a board. When someone is archived, their open tasks are unassigned automatically.",
        ),
        Slide(
            title="Reach people, or whole teams",
            render=teams,
            steps=3,
            notes="Messages to a person or a group, with read receipts per recipient, and # tags that point "
            "to the work itself.",
        ),
        Slide(
            title="Work with partners, safely",
            render=partners,
            steps=3,
            notes="With a vendor, create an organization for the job and invite their people: you decide "
            "exactly what they see, for example one episode.",
        ),
        Slide(title="What changes for you", render=compare, steps=4, notes="Before and after."),
        Slide(title="Run your production, not after it", render=end, notes="tgzr.org: sign up, download."),
    ],
)
