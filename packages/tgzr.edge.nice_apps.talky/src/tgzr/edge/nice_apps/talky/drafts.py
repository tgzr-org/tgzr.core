"""Drafts: what the member typed and did not send, per conversation, on this computer only.

Kept in the app's folder (``<apps_dir>/talky/drafts/<entity id>.json``), never in user documents
(talky.md). A draft is cleared on send and dropped after 30 days. Without a home (tests), they
stay in memory.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

MAX_AGE = 30 * 24 * 3600

_memory: dict[str, str] = {}


def _folder(apps_dir: Path | None) -> Path | None:
    return None if apps_dir is None else apps_dir / "talky" / "drafts"


def _path(apps_dir: Path | None, entity_id: str) -> Path | None:
    folder = _folder(apps_dir)
    if folder is None or not entity_id.replace("-", "").isalnum():
        return None
    return folder / f"{entity_id}.json"


def load(apps_dir: Path | None, entity_id: str) -> str:
    path = _path(apps_dir, entity_id)
    if path is None:
        return _memory.get(entity_id, "")
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return ""
    if time.time() - float(data.get("saved", 0)) > MAX_AGE:
        path.unlink(missing_ok=True)
        return ""
    return str(data.get("text", ""))


def save(apps_dir: Path | None, entity_id: str, text: str) -> None:
    path = _path(apps_dir, entity_id)
    if path is None:
        if text:
            _memory[entity_id] = text
        else:
            _memory.pop(entity_id, None)
        return
    if not text.strip():
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"text": text, "saved": time.time()}), "utf-8")


def clear(apps_dir: Path | None, entity_id: str) -> None:
    save(apps_dir, entity_id, "")


def drop_old(apps_dir: Path | None) -> int:
    """Remove drafts older than 30 days; how many were removed."""
    folder = _folder(apps_dir)
    if folder is None or not folder.is_dir():
        return 0
    removed = 0
    for path in folder.glob("*.json"):
        try:
            if time.time() - float(json.loads(path.read_text("utf-8")).get("saved", 0)) > MAX_AGE:
                path.unlink()
                removed += 1
        except (OSError, ValueError):
            continue
    return removed
