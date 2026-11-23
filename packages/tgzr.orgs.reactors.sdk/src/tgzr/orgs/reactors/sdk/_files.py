"""Atomic small-file writes for the checkpoint and the dead letters."""

from __future__ import annotations

import os
import time
from pathlib import Path

__all__ = ["write_atomically"]


def write_atomically(path: Path, text: str, *, attempts: int = 50, delay: float = 0.02) -> None:
    """Write ``text`` to a temporary file, then rename it over ``path``.

    On Windows the rename fails with ``PermissionError`` while another process
    (a monitoring tool, ``type state.json``) has ``path`` open: retried for up
    to about a second before giving up."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(attempts):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
