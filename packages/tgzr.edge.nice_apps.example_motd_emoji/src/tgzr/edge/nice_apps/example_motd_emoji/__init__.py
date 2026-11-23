"""Example app for tgzr.edge.nice_client: another implementation of the MOTD service.

It requires ``tgzr.edge.nice_apps.example_motd`` (the contract), implements
:class:`~tgzr.edge.nice_apps.example_motd.service.MotdService` with
emoji-only messages, and provides it with the default priority of
``app.provide`` (``PROD``), above the base app's ``DEFAULT``: once installed,
every app using the MOTD service gets emojis.

The entry point (``pyproject.toml``)::

    [project.entry-points."tgzr.edge.nice_client.plugins"]
    example_motd_emoji = "tgzr.edge.nice_apps.example_motd_emoji:MotdEmojiPlugin"
"""

from __future__ import annotations

import random

from tgzr.edge.nice_apps.example_motd.service import MotdService
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.plugins import AppPlugin

try:
    from tgzr.edge.nice_apps.example_motd_emoji._version import __version__
except ImportError:  # pragma: no cover - not built yet
    __version__ = "0.0.0"

__all__ = ["MESSAGES", "EmojiMotd", "MotdEmojiPlugin", "app"]

MESSAGES = (
    "☀️ ☕ 💻",
    "💾 💾 💾",
    "🌱 ➡️ 🌳",
    "🧘 💧 🚶",
    "✅ 🔜 🏆",
    "🙋 ❓ 💡",
    "🎬 🎨 🚀",
)


class EmojiMotd(MotdService):
    """Implements the contract (subclassing the base app's ``PoolMotd`` would
    work too, but would tie this app to its internals)."""

    def message(self) -> str:
        return random.choice(MESSAGES)


app = NiceApp(
    "example_motd_emoji",
    title="Emoji message of the day",
    description="Replaces the MOTD service's messages with emojis.",
    icon="emoji_emotions",
    client_api=">=3,<4",  # services (D65): unchanged in client API 3
)
app.provide(MotdService, EmojiMotd)  # ServicePriority.PROD: replaces the base app's DEFAULT


class MotdEmojiPlugin(AppPlugin):
    def get_app(self) -> NiceApp:
        return app
