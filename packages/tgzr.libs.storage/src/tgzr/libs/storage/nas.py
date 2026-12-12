"""The NAS backend (V3-D63): a folder every computer mounts, at its path for this platform.
Stamps are sidecars (:mod:`.stamps`)."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tgzr.orgs.modules.storage.contract import NAS, Credentials, NasConfig, current_platform

from .local_folder import LocalMarker, read_marker
from .paths import local_path
from .plugin import Entry, NotConfigured, NotFound, StorageBackend
from .stamps import RESERVED, Stamp, sidecar_path

__all__ = ["NasBackend"]


class NasBackend(StorageBackend):
    """The OS decides who reads the folder: no credentials."""

    type = NAS

    def __init__(self, config: NasConfig, credentials: Credentials, client: Any) -> None:
        super().__init__(config, credentials, client)
        platform = current_platform()
        root = config.roots.get(platform)
        if not root:
            raise NotConfigured(
                f"this NAS has no folder for {platform} (it has: {', '.join(sorted(config.roots))}); "
                "ask an admin to set it in Storage"
            )
        self.root = Path(root)
        if not self.root.is_dir():
            raise NotConfigured(f"{self.root} is not reachable from this computer: mount the NAS")

    def local_folder_problem(self, local: Path, marker: LocalMarker) -> str | None:
        """The local folder is the NAS folder, inside it or holds it (paths resolved), or the NAS
        folder holds the local folder's marker (the same folder through another mount)."""
        here, root = local.resolve(), self.root.resolve()
        if here == root:
            return f"{local} is the NAS folder itself"
        if root in here.parents:
            return f"{local} is inside the NAS folder {self.root}"
        if here in root.parents:
            return f"{local} holds the NAS folder {self.root}"
        seen = read_marker(root)
        if seen is not None and seen.token == marker.token:
            return f"{local} is the NAS folder {self.root}, reached through another path"
        return None

    def _path(self, path: str) -> Path:
        return local_path(self.root, path)

    def _entry(self, path: str, p: Path) -> Entry:
        st = p.stat()
        modified = datetime.fromtimestamp(st.st_mtime, timezone.utc)
        return Entry(path=path, is_dir=p.is_dir(), size=0 if p.is_dir() else st.st_size, modified=modified)

    def stat(self, path: str) -> Entry | None:
        p = self._path(path)
        return self._entry(path, p) if p.exists() else None

    def list(self, path: str) -> list[Entry]:
        p = self._path(path)
        if not p.is_dir():
            raise NotFound(f"no folder {path!r} in the storage")
        return [
            self._entry(f"{path}/{c.name}" if path else c.name, c) for c in sorted(p.iterdir()) if c.name != RESERVED
        ]

    def download(self, path: str, dest: Path) -> None:
        shutil.copy2(self._path(path), dest)

    def upload(self, src: Path, path: str, stamp: Stamp) -> Entry:
        target = self._path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        entry = self._entry(path, target)
        sidecar = self._path(sidecar_path(path))
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_bytes(stamp.to_json(entry.size, entry.modified))
        return entry

    def read_stamp(self, path: str) -> Stamp | None:
        sidecar = self._path(sidecar_path(path))
        entry = self.stat(path)
        if entry is None or not sidecar.is_file():
            return None
        return Stamp.from_json(sidecar.read_bytes(), entry.size, entry.modified)

    def make_folder(self, path: str) -> None:
        self._path(path).mkdir(parents=True, exist_ok=True)

    def delete(self, path: str) -> None:
        p = self._path(path)
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
            self._path(sidecar_path(path)).unlink(missing_ok=True)
        else:
            raise NotFound(f"no file or folder {path!r} in the storage")
