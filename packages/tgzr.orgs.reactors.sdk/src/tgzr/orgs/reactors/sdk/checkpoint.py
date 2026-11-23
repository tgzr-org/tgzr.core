"""The reactor's position in the org's event log, kept in a small JSON file.

The org never remembers where a subscriber is: the subscriber does. Save the
position *after* an event is handled, and resume from it: an event is then
handled at least once, never skipped. (A crash between "handled" and "saved"
replays that one event; the commands a rule sends carry idempotency keys derived
from the event, so the org replays their first results instead of running them
twice: see :class:`~tgzr.orgs.reactors.sdk.Context`.)

A position only means something on the org that issued it, so the file also
records the org's URL, and a file written for another org is refused: resuming
there at a foreign position would silently skip (or replay) events.
"""

from __future__ import annotations

import json
from pathlib import Path

from tgzr.orgs.reactors.sdk._files import write_atomically


class CheckpointMismatch(Exception):
    """The state file belongs to another org (or doesn't say which)."""


def _norm(url: str) -> str:
    return url.rstrip("/")


class Checkpoint:
    """``{"org": <url>, "position": <n>}`` in ``path``."""

    def __init__(self, path: Path | str, org_url: str):
        self.path = Path(path)
        self.org_url = _norm(org_url)
        self._position = self._read()

    def _read(self) -> int | None:
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            return None
        org = data.get("org")
        if org is None:
            raise CheckpointMismatch(
                f"{self.path} does not say which org its position {data.get('position')} belongs to. "
                f'If it is {self.org_url}, add "org": "{self.org_url}" to it; '
                "otherwise delete it (the next run starts as TGZR_REACTOR_START says)."
            )
        if _norm(org) != self.org_url:
            raise CheckpointMismatch(
                f"{self.path} holds a position on {org}, not on {self.org_url}. Use another "
                "TGZR_REACTOR_STATE_FILE for this org, or delete the file to start over."
            )
        return int(data["position"])

    @property
    def position(self) -> int | None:
        return self._position

    def save(self, position: int) -> None:
        """Atomic (write a temporary file, then rename) and never moves backwards."""
        if self._position is not None and position <= self._position:
            return
        write_atomically(self.path, json.dumps({"org": self.org_url, "position": position}))
        self._position = position
