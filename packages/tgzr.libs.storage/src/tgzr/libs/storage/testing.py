"""Test a storage backend without an org (V3-D63)::

    from tgzr.libs.storage.testing import FakeOrg, row

    org = FakeOrg([row("partner", "ftp", config)], credentials=Credentials(values={"password": "pw"}))
    storages = org.storages(tmp_path, {"ftp": FtpBackend})
    storages.config.set_local_root("partner", str(tmp_path / "local"))
    with storages.storage("partner") as s:
        s.push("shots")

No network, no org: ``FakeOrg`` answers the storage module's queries; the backend is real.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from tgzr.orgs.contract import Problem, ProblemCode, ProblemError
from tgzr.orgs.modules.storage import contract
from tgzr.orgs.modules.storage.contract import Credentials, StorageRow

from .config import MemorySecrets
from .plugin import StorageBackend
from .storages import Storages

__all__ = ["FakeOrg", "row"]


def row(name: str, type_name: str, config: Mapping[str, Any]) -> StorageRow:
    """A storage definition, as ``storage.storages`` gives it."""
    return StorageRow(id=f"id-{name}", name=name, type=type_name, config=dict(config))


class FakeOrg:
    """An org session answering the storage module's queries: ``storages``, and
    ``credentials`` for the granted names (all by default). ``credentials``: the same
    credentials for every storage, or a function of the storage's name; they are issued to
    ``member_id`` unless they name a member. ``member_names`` answers ``storage.member_names``.
    ``issued`` lists the names credentials were asked for, in order."""

    org_url = "https://org.test"

    def __init__(
        self,
        rows: Iterable[StorageRow],
        *,
        granted: Iterable[str] | None = None,
        credentials: Credentials | Callable[[str], Credentials] | None = None,
        member_id: str | None = "member-1",
        member_names: Mapping[str, str] | None = None,
    ) -> None:
        self.rows = list(rows)
        self.granted = None if granted is None else set(granted)
        self._credentials = credentials or Credentials()
        self.issued: list[str] = []
        self.member_id = member_id
        self.member_names = dict(member_names if member_names is not None else {"member-1": "Ben"})

    def query(self, ref: Any, params: Any = None) -> Any:
        if ref.name == contract.storages.name:
            return list(self.rows)
        if ref.name == contract.credentials.name:
            name = params["name"]
            if name not in {r.name for r in self.rows}:
                raise ProblemError.of(ProblemCode.NOT_FOUND, f"no storage {name!r}")
            if self.granted is not None and name not in self.granted:
                raise ProblemError(Problem.of(ProblemCode.PERMISSION_DENIED, contract.OBJECT_TYPE))
            self.issued.append(name)
            made = self._credentials
            issued = made(name) if callable(made) else made
            return issued if issued.member_id else issued.model_copy(update={"member_id": self.member_id})
        if ref.name == contract.member_names.name:
            ids = params["ids"] if isinstance(params, dict) else params.ids
            return {i: self.member_names[i] for i in ids if i in self.member_names}
        raise ProblemError.of(ProblemCode.NOT_FOUND, f"FakeOrg answers no {ref.name!r}")

    def storages(self, folder: Path, backends: Mapping[str, type[StorageBackend]]) -> Storages:
        """:class:`Storages` on this fake org, configured in ``folder``, client secrets in memory."""
        return Storages(self.org_url, folder, self, backends=backends, secrets=MemorySecrets())
