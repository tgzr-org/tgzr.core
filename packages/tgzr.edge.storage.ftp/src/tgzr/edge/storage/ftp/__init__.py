"""The FTP storage backend (V3-D63): ``ftplib``, FTPS (explicit TLS, protected data) unless
the storage's ``tls`` is off. Listings use MLSD (RFC 3659): a server without it is refused
with a message, not guessed at. Stamps are sidecars (:mod:`tgzr.libs.storage.stamps`)."""

from __future__ import annotations

import ftplib
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tgzr.libs.storage import Entry, NotFound, Stamp, StorageBackend, StorageError
from tgzr.libs.storage.stamps import RESERVED, sidecar_path
from tgzr.orgs.modules.storage.contract import Credentials
from tgzr.orgs.modules.storage_ftp.contract import FTP, FtpConfig

from ._version import __version__ as __version__

__all__ = ["FtpBackend"]

TIMEOUT = 30.0


def _modified(facts: dict[str, str]) -> datetime | None:
    raw = facts.get("modify", "")[:14]
    try:
        return datetime.strptime(raw, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class FtpBackend(StorageBackend):
    """One connection per backend (the :class:`~tgzr.libs.storage.Storage` closes it)."""

    type = FTP

    def __init__(self, config: FtpConfig, credentials: Credentials, client: Any) -> None:
        super().__init__(config, credentials, client)
        self.root = "/" + config.root.strip("/")
        ftp: ftplib.FTP = ftplib.FTP_TLS(timeout=TIMEOUT) if config.tls else ftplib.FTP(timeout=TIMEOUT)
        try:
            ftp.connect(config.host, config.port)
            ftp.login(config.user, credentials.values["password"])
            if isinstance(ftp, ftplib.FTP_TLS):
                ftp.prot_p()
        except (OSError, ftplib.Error) as e:
            ftp.close()
            raise StorageError(f"cannot sign in to ftp://{config.host}:{config.port} as {config.user}: {e}") from e
        self.ftp = ftp

    def _full(self, path: str) -> str:
        return f"{self.root.rstrip('/')}/{path}" if path else self.root

    def _mlsd(self, path: str) -> list[tuple[str, dict[str, str]]]:
        try:
            return [(n, f) for n, f in self.ftp.mlsd(self._full(path)) if f.get("type") in ("file", "dir")]
        except ftplib.error_perm as e:
            if str(e).startswith("500") or str(e).startswith("502"):
                raise StorageError(f"the FTP server does not list with MLSD (RFC 3659): {e}") from e
            raise NotFound(f"no folder {path!r} in the storage") from None

    def _entry(self, path: str, facts: dict[str, str]) -> Entry:
        is_dir = facts.get("type") == "dir"
        size = 0 if is_dir else int(facts.get("size", "0") or 0)
        return Entry(path=path, is_dir=is_dir, size=size, modified=_modified(facts))

    def stat(self, path: str) -> Entry | None:
        if not path:
            return Entry(path="", is_dir=True)
        folder, _, name = path.rpartition("/")
        try:
            children = self._mlsd(folder)
        except NotFound:
            return None
        for n, facts in children:
            if n == name:
                return self._entry(path, facts)
        return None

    def list(self, path: str) -> list[Entry]:
        return sorted(
            (self._entry(f"{path}/{n}" if path else n, f) for n, f in self._mlsd(path) if n != RESERVED),
            key=lambda e: e.path,
        )

    def _mlst(self, path: str) -> Entry:
        """One file's entry (MLST: one command, not the folder's listing)."""
        answer = self.ftp.sendcmd(f"MLST {self._full(path)}")
        line = next((ln for ln in answer.splitlines() if ln.startswith(" ")), "")
        facts = dict(part.split("=", 1) for part in line.strip().split(" ", 1)[0].split(";") if "=" in part)
        return self._entry(path, {k.lower(): v for k, v in facts.items()})

    def download(self, path: str, dest: Path) -> None:
        with dest.open("wb") as f:
            self.ftp.retrbinary(f"RETR {self._full(path)}", f.write)

    def upload(self, src: Path, path: str, stamp: Stamp) -> Entry:
        folder = path.rpartition("/")[0]
        if folder:
            self.make_folder(folder)
        with src.open("rb") as f:
            self.ftp.storbinary(f"STOR {self._full(path)}", f)
        entry = self._mlst(path)
        sidecar = sidecar_path(path)
        self.make_folder(sidecar.rpartition("/")[0])
        self.ftp.storbinary(f"STOR {self._full(sidecar)}", io.BytesIO(stamp.to_json(entry.size, entry.modified)))
        return entry

    def read_stamp(self, path: str) -> Stamp | None:
        try:
            entry = self._mlst(path)
        except ftplib.error_perm:
            return None
        raw = io.BytesIO()
        try:
            self.ftp.retrbinary(f"RETR {self._full(sidecar_path(path))}", raw.write)
        except ftplib.error_perm:
            return None
        return Stamp.from_json(raw.getvalue(), entry.size, entry.modified)

    def make_folder(self, path: str) -> None:
        done = ""
        for part in path.split("/"):
            done = f"{done}/{part}" if done else part
            entry = self.stat(done)
            if entry is None:
                self.ftp.mkd(self._full(done))
            elif not entry.is_dir:
                raise StorageError(f"{done!r} is a file in the storage, not a folder")

    def delete(self, path: str) -> None:
        entry = self.stat(path)
        if entry is None:
            raise NotFound(f"no file or folder {path!r} in the storage")
        if not entry.is_dir:
            self.ftp.delete(self._full(path))
            try:
                self.ftp.delete(self._full(sidecar_path(path)))
            except ftplib.error_perm:
                pass  # pushed by something else: no sidecar
            return
        for name, facts in self._mlsd(path):  # .tgzr too
            sub = f"{path}/{name}" if path else name
            if facts.get("type") == "dir":
                self.delete(sub)
            else:
                self.ftp.delete(self._full(sub))
        self.ftp.rmd(self._full(path))

    def close(self) -> None:
        try:
            self.ftp.quit()
        except (OSError, ftplib.Error):
            self.ftp.close()
