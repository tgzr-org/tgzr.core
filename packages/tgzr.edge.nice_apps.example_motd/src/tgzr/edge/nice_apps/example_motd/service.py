"""The MOTD service: its contract and the default implementation.

Other apps import :class:`MotdService` (the contract) and ask the client for
the bound implementation::

    from tgzr.edge.nice_apps.example_motd.service import MotdService

    motd = app.require(MotdService)
    motd.get().message()

An app offering another implementation subclasses :class:`MotdService` and
calls ``app.provide(MotdService, TheirMotd)`` (see
``tgzr.edge.nice_apps.example_motd_emoji``).
"""

from __future__ import annotations

import random
from abc import abstractmethod

from tgzr.edge.nice_client.services import Service

__all__ = ["MESSAGES", "MotdService", "PoolMotd"]


class MotdService(Service):
    """The contract: a message of the day."""

    @abstractmethod
    def message(self) -> str:
        """A message to show the user; may differ on each call."""


MESSAGES = (
    "Save early, save often.",
    "The best time to plant a tree was 20 years ago. The second best time is now.",
    "Simple is better than complex.",
    "A good review is a gift: give one today.",
    "Take a break, stretch, drink some water.",
    "Done is better than perfect.",
    "Ask the question: someone else wonders too.",
)


class PoolMotd(MotdService):
    """The default implementation: a message picked from a fixed pool."""

    def message(self) -> str:
        return random.choice(MESSAGES)
