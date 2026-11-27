"""The deck engine: stories of slides built from SVG symbols (no TGZR client needed)."""

from .host import DeckHost, StandaloneHost
from .model import FRAME_H, FRAME_W, MAX_STEPS, Slide, Story
from .stage import Deck, SlideContext
from .symbols import SymbolBank, SymbolError

__all__ = [
    "FRAME_H",
    "FRAME_W",
    "MAX_STEPS",
    "Deck",
    "DeckHost",
    "Slide",
    "SlideContext",
    "StandaloneHost",
    "Story",
    "SymbolBank",
    "SymbolError",
]
