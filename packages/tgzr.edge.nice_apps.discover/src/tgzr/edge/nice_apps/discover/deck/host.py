"""Where a deck runs: in the TGZR client (an app page) or standalone (``tgzr-discover``).

The deck engine never imports the client: the client's host lives in the app's
pages module, the standalone one here.
"""

from __future__ import annotations

import json
from typing import Protocol

from nicegui import Client

__all__ = ["DeckHost", "StandaloneHost"]


class DeckHost(Protocol):
    fills_window: bool  # the deck is the whole page (no shell around it)

    def set_presenting(self, on: bool) -> None:
        """Hide (True) or show again (False) what surrounds the deck."""

    def url(self, path: str) -> str:
        """The URL of a discover path: ``/`` (the stories), ``/<story id>``."""

    def replace_address(self, client: Client, url: str) -> None:
        """Show ``url`` as the page's address, in place of the current one, without drawing the page again."""


class StandaloneHost:
    fills_window = True

    def set_presenting(self, on: bool) -> None:
        pass  # nothing around the deck

    def url(self, path: str) -> str:
        return path

    def replace_address(self, client: Client, url: str) -> None:
        client.run_javascript(f"history.replaceState(history.state, '', {json.dumps(url)})")
