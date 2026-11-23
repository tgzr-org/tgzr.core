"""Dead letters: events a rule kept failing on, parked so the reactor can move on (V3-D6).

When a rule fails ``max_attempts`` times on an event (a bug, a command the org
keeps rejecting), the reactor parks that (event, rule) pair here and continues
with the next event. Nothing is dropped silently: the reactor logs it, and an
admin lists, retries or drops parked events::

    tgzr.orgs.reactors.example dead-letters list
    tgzr.orgs.reactors.example dead-letters retry            # all of them
    tgzr.orgs.reactors.example dead-letters retry <event_id>
    tgzr.orgs.reactors.example dead-letters drop <event_id>

A retry runs the rule again with the same idempotency keys, so a command that
did reach the org the first time is replayed, not run twice.

The file is a JSON list, rewritten atomically. Like the checkpoint it names its
org, and a file written for another org is refused. Run one reactor process
per state and dead-letter file.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from tgzr.orgs.contract import StoredEvent
from tgzr.orgs.reactors.sdk._files import write_atomically

__all__ = ["DeadLetter", "DeadLetters"]


class DeadLetter(BaseModel):
    """One parked (event, rule) pair."""

    rule: str
    event: StoredEvent
    error: str
    attempts: int
    parked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def key(self) -> tuple[str, str]:
        return (self.event.event_id, self.rule)


class DeadLetters:
    """The dead-letter file of a reactor (``ReactorSettings.dead_letter_file``)."""

    def __init__(self, path: Path | str, org_url: str) -> None:
        self.path = Path(path)
        self.org_url = org_url.rstrip("/")
        self._items: list[DeadLetter] = self._read()

    def _read(self) -> list[DeadLetter]:
        try:
            data: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        org = str(data.get("org") or "").rstrip("/")
        if org != self.org_url:
            raise ValueError(
                f"{self.path} holds dead letters of {org or 'an unnamed org'}, not of {self.org_url}. "
                "Use another TGZR_REACTOR_DEAD_LETTER_FILE for this org."
            )
        return [DeadLetter.model_validate(item) for item in data.get("items", [])]

    def _write(self) -> None:
        body = {"org": self.org_url, "items": [d.model_dump(mode="json") for d in self._items]}
        write_atomically(self.path, json.dumps(body, indent=1))

    def __len__(self) -> int:
        return len(self._items)

    def entries(self) -> list[DeadLetter]:
        """Parked events, oldest first."""
        return sorted(self._items, key=lambda d: (d.event.position, d.rule))

    def park(self, rule: str, event: StoredEvent, error: str, attempts: int) -> DeadLetter:
        """Park (or re-park, replacing the previous entry) ``event`` for ``rule``."""
        letter = DeadLetter(rule=rule, event=event, error=error, attempts=attempts)
        self._items = [d for d in self._items if d.key != letter.key] + [letter]
        self._write()
        return letter

    def remove(self, letter: DeadLetter) -> None:
        self._items = [d for d in self._items if d.key != letter.key]
        self._write()

    def select(self, event_ids: list[str] | None = None) -> list[DeadLetter]:
        """The parked letters of ``event_ids`` (all of them when ``None``)."""
        letters = self.entries()
        if event_ids is None:
            return letters
        wanted = set(event_ids)
        return [d for d in letters if d.event.event_id in wanted]
