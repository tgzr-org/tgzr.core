"""The two pages, for the app and for the standalone deck: the stories, and one story."""

from __future__ import annotations

from nicegui import ui

from .deck import Deck, DeckHost
from .stories import STORIES, get_story

__all__ = ["parse_slide", "stories_page", "story_page"]


def parse_slide(value: str) -> int:
    """The URL's ``?slide=`` (1-based); anything else is the first slide."""
    try:
        return max(int(value), 1)
    except ValueError:
        return 1


def stories_page(host: DeckHost) -> None:
    """A card per story: title, tagline, who it is for, how long."""
    with ui.column().classes("w-full items-center gap-6 p-6").mark("stories"):
        ui.label("Discover TGZR").classes("text-h4 font-bold")
        ui.label("Stories to present TGZR: press F to present, the arrows or a click to go on.").classes(
            "opacity-70 text-center"
        )
        with ui.row().classes("w-full justify-center gap-6"):
            for story in STORIES:
                url = host.url(f"/{story.id}")
                with (
                    ui.card()
                    .classes("w-80 cursor-pointer hover:shadow-lg")
                    .on("click", lambda _e=None, url=url: ui.navigate.to(url))
                    .mark(f"story-{story.id}")
                ):
                    ui.label(story.title).classes("text-h6")
                    if story.tagline:
                        ui.label(story.tagline).classes("opacity-80")
                    with ui.row().classes("items-center gap-2 text-sm opacity-70"):
                        ui.icon("schedule")
                        ui.label(f"{story.minutes} min · {len(story.slides)} slides")
                    if story.audience:
                        with ui.row().classes("gap-1"):
                            for who in story.audience:
                                ui.badge(who).props("outline")


def story_page(host: DeckHost, story_id: str, slide: int = 1) -> Deck | None:
    story = get_story(story_id)
    if story is None:
        with ui.column().classes("w-full items-center gap-4 p-6"):
            ui.label(f"There is no story {story_id!r}.").classes("text-negative").mark("unknown-story")
            ui.button("All the stories", on_click=lambda: ui.navigate.to(host.url("/"))).props("flat")
        return None
    return Deck(story, host, slide=slide)
