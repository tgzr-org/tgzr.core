"""The stories, in the order the stories page lists them.

A story is a folder: ``story.py`` defines ``STORY`` (a :class:`~..deck.Story`),
``symbols/`` holds its own symbols; :mod:`.kit` has the slide parts they share.
Add a story here (stories from other packages, through an entry point, may come later).
"""

from __future__ import annotations

from ..deck import Story
from .artists.story import STORY as ARTISTS
from .deepdive.story import STORY as DEEPDIVE
from .devs.story import STORY as DEVS
from .indie.story import STORY as INDIE
from .intro.story import STORY as INTRO
from .it.story import STORY as IT
from .managers.story import STORY as MANAGERS
from .overview.story import STORY as OVERVIEW

__all__ = ["STORIES", "get_story"]

STORIES: list[Story] = [INTRO, ARTISTS, MANAGERS, DEVS, IT, INDIE, OVERVIEW, DEEPDIVE]


def get_story(story_id: str) -> Story | None:
    return next((s for s in STORIES if s.id == story_id), None)
