"""Where a deck runs: in the TGZR client (an app page) or standalone (``tgzr-discover``).

The deck engine never imports the client: the client's host lives in the app's
pages module, the standalone one here.
"""

from __future__ import annotations

from typing import Protocol

__all__ = ["DeckHost", "StandaloneHost"]


class DeckHost(Protocol):
    fills_window: bool  # the deck is the whole page (no shell around it)

    def set_presenting(self, on: bool) -> None:
        """Hide (True) or show again (False) what surrounds the deck."""

    def url(self, path: str) -> str:
        """The URL of a discover path: ``/`` (the stories), ``/<story id>``."""


class StandaloneHost:
    fills_window = True

    def set_presenting(self, on: bool) -> None:
        pass  # nothing around the deck

    def url(self, path: str) -> str:
        return path
