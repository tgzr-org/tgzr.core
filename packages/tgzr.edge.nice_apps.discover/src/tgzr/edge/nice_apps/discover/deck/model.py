"""Stories and slides: what a story module declares.

A story is a list of slides. Each slide has a title (the outline), speaker notes,
a number of steps (the parts it reveals one after the other) and a ``render``
function that builds the slide in a :class:`~.stage.SlideContext`, in the
slide's own coordinates: a 1920 x 1080 frame, scaled to the screen::

    def welcome(s: SlideContext) -> None:
        s.title("Your world, in one window")
        s.symbol("person", x=760, y=360, w=400)
        s.text("For artists", x=760, y=800, step=2)

    STORY = Story(
        id="intro",
        title="Discover TGZR",
        minutes=5,
        slides=[Slide(title="Welcome", render=welcome, steps=2, notes="Say hello.")],
        symbols_dir=Path(__file__).parent / "symbols",
    )
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    from .stage import SlideContext

__all__ = ["FRAME_H", "FRAME_W", "MAX_STEPS", "Slide", "Story"]

FRAME_W = 1920  # a slide's coordinates: x from 0 to FRAME_W, y from 0 to FRAME_H
FRAME_H = 1080
MAX_STEPS = 12  # steps per slide (the stage's CSS has one rule per step)


class Slide(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    title: str = Field(description="In the outline")
    render: Callable[[SlideContext], Any] = Field(description="Builds the slide (sync)")
    steps: int = Field(1, ge=1, le=MAX_STEPS, description="Parts revealed one after the other")
    notes: str = Field("", description="Speaker notes (markdown)")


class Story(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", description="Its URL: /<id>; its symbols: <id>.<name>")
    title: str
    tagline: str = ""
    audience: list[str] = Field(default_factory=list, description="Who it is for: everyone, artists...")
    minutes: int = Field(ge=1, description="How long it takes to present")
    slides: list[Slide] = Field(min_length=1)
    symbols_dir: Path | None = Field(None, description="The story's own symbols (*.svg): <id>.<file stem>")

    @model_validator(mode="after")
    def _symbols_dir_exists(self) -> Story:
        if self.symbols_dir is not None and not self.symbols_dir.is_dir():
            raise ValueError(f"story {self.id!r}: symbols_dir is not a folder: {self.symbols_dir}")
        return self
