"""Storage paths: POSIX, relative to the storage's root, never escaping it (V3-D63)."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from .plugin import InvalidPath
from .stamps import RESERVED

__all__ = ["child", "local_path", "parent", "storage_path"]


def storage_path(path: str) -> str:
    """``path`` as a clean storage path (``""``: the root). Backslashes are separators; ``.``
    and empty parts are dropped; ``..``, drive letters and ``.tgzr`` (sidecars) are refused."""
    text = (path or "").replace("\\", "/").strip()
    parts: list[str] = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or (len(part) == 2 and part[1] == ":"):
            raise InvalidPath(f"{path!r} leaves the storage: give a path inside it, like 'shots/sh010'")
        if part == RESERVED:
            raise InvalidPath(f"{path!r}: {RESERVED!r} is tgzr's own (what pushes record): pick another name")
        parts.append(part)
    return "/".join(parts)


def child(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def parent(path: str) -> str:
    return str(PurePosixPath(path).parent).lstrip(".") if "/" in path else ""


def local_path(root: Path, path: str) -> Path:
    """The local file or folder of a storage path, under the local folder ``root``."""
    return root.joinpath(*path.split("/")) if path else root
