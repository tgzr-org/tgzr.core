"""The app's data: short notes, kept in a JSON file of the org's ``apps`` folder.

No UI here, so it is easy to test.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Note:
    text: str
    created: str  # ISO 8601, local time


class NoteStore:
    """Notes in ``path`` (a JSON list), or in memory when ``path`` is None."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._notes: list[Note] = []
        if path is not None and path.is_file():
            self._notes = [Note(**n) for n in json.loads(path.read_text(encoding="utf-8"))]
        self.count = len(self._notes)  # a plain attribute, so NiceGUI can bind to it

    def all(self) -> list[Note]:
        return list(self._notes)

    def get(self, index: int) -> Note:
        """Raises IndexError for an unknown index (negative ones too)."""
        if not 0 <= index < len(self._notes):
            raise IndexError(f"no note #{index}")
        return self._notes[index]

    def add(self, text: str) -> Note:
        text = text.strip()
        if not text:
            raise ValueError("a note needs some text")
        note = Note(text, datetime.now().isoformat(timespec="seconds"))
        self._notes.append(note)
        self._save()
        return note

    def remove(self, index: int) -> Note:
        note = self.get(index)
        del self._notes[index]
        self._save()
        return note

    def _save(self) -> None:
        self.count = len(self._notes)
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(n) for n in self._notes], indent=2), encoding="utf-8")
        tmp.replace(self.path)
