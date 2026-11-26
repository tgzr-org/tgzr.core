"""The environment store (requirements-and-environments.md, V3-D20).

::

    <home>/envs/<hash[:2]>/<lock_hash>/
      env.json        # written last, atomically
      lock.txt        # the lock it was built from
      build.log
      venv/ | site/   # the environment
    <home>/envs/<hash[:2]>/<lock_hash>.lock   # the build lock (one per hash)
    <home>/envs/pins.json                     # pinned hashes

Building takes a file lock per hash, so concurrent requests (threads or
processes) build once. An environment is usable only once its ``env.json``
says ``ready``; it is never modified afterwards, except ``last_used_at``.
A failed build keeps its ``build.log``, records a plain sentence and is
retried on the next request.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from filelock import FileLock
from tgzr.edge.home_manager.home import read_json, write_json

from .policy import (
    AcceptAll,
    CredentialLookup,
    IndexRef,
    PolicyRefused,
    PublisherPolicy,
    index_env,
    keyring_credentials,
    lock_indexes,
    lock_other_sources,
)

__all__ = [
    "BuildFailed",
    "BuildRequest",
    "CommandRunner",
    "EnvInfo",
    "EnvStore",
    "Progress",
    "UvBuilder",
    "plain_error",
]

Kind = Literal["venv", "target"]
Progress = Callable[[str], None]
_HASH = re.compile(r"^[0-9a-zA-Z_-]{8,128}$")

# uv's messages mapped to a sentence (from V2 nice_client/installer.py).
_PLAIN = (
    (r"No solution found|unsatisfiable|conflict", "It does not work with what is already installed."),
    (
        r"not found in the package registry|was not found in|No matching distribution|is not on",
        "It is not available from your organization's sources.",
    ),
    (r"requires-python|Python>=|incompatible with the current Python", "It does not support this computer's Python."),
    (
        r"(Connect|Read)(Error|Timeout)|Failed to fetch|Could not connect|Network|timed out|dns error",
        "The package source could not be reached: check your connection.",
    ),
    (r"[Hh]ash mismatch|hashes", "A downloaded package did not match the lock: the package source may have changed."),
    (r"No interpreter found|No download found for request|python.* not found", "The required Python is not available."),
)


def plain_error(details: str) -> str:
    """A sentence for the user from uv's (or the build's) error text."""
    for pattern, message in _PLAIN:
        if re.search(pattern, details, re.IGNORECASE):
            return message
    return "Something went wrong while building the environment."


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class EnvInfo:
    """The content of ``env.json`` plus where it is."""

    lock_hash: str
    path: Path
    kind: Kind
    interpreter: str
    status: Literal["ready", "failed"]
    org: str = ""
    spec_hash: str = ""
    target: dict[str, Any] = field(default_factory=dict[str, Any])
    created_at: str = ""
    last_used_at: str = ""
    size: int = 0
    error: str = ""

    @property
    def ready(self) -> bool:
        return self.status == "ready"

    @property
    def env_path(self) -> Path:
        """``venv/`` or ``site/``."""
        return self.path / ("venv" if self.kind == "venv" else "site")

    @property
    def python(self) -> Path | None:
        """The venv's interpreter (``None`` for a ``--target`` folder)."""
        if self.kind != "venv":
            return None
        return self.env_path / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")

    @property
    def last_used(self) -> float:
        try:
            return datetime.fromisoformat(self.last_used_at or self.created_at).timestamp()
        except ValueError:
            return 0.0

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("path")
        data.pop("lock_hash")
        return data

    def summary(self) -> dict[str, Any]:
        return {"hash": self.lock_hash, "path": str(self.path), **self.to_json()}


@dataclass(frozen=True)
class BuildRequest:
    lock_hash: str
    lock_text: str
    kind: Kind = "venv"
    interpreter: str = ""  # venv: a version ("3.12"); target: the DCC's python executable
    org: str = ""
    spec_hash: str = ""
    target: Mapping[str, Any] = field(default_factory=dict[str, Any])
    what: str = "This environment"  # for the publisher policy's message


class BuildFailed(Exception):
    """A build failed: ``str()`` is the plain sentence, ``details`` uv's text."""

    def __init__(self, message: str, details: str = "", log_path: Path | None = None) -> None:
        super().__init__(message)
        self.details = details
        self.log_path = log_path


CommandRunner = Callable[[Sequence[str], Mapping[str, str], Path], int]
"""Runs one command with extra environment variables, appending its output to the log; returns the exit code."""


def run_command(cmd: Sequence[str], env: Mapping[str, str], log: Path) -> int:
    with log.open("a", encoding="utf-8") as f:
        f.write(f"$ {' '.join(cmd)}\n")
        f.flush()
        proc = subprocess.run(
            list(cmd),
            env={**os.environ, **env},
            stdout=f,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        f.write(f"[exit {proc.returncode}]\n")
    return proc.returncode


class UvBuilder:
    """Builds with uv: ``venv`` (``uv python install``, ``uv venv``,
    ``uv pip sync --require-hashes``) or ``target`` (``uv pip install --target
    site/ --python <dcc python> --no-deps --require-hashes``)."""

    def __init__(self, uv: str | None = None, runner: CommandRunner = run_command) -> None:
        self._uv = uv
        self.runner = runner

    @property
    def uv(self) -> str:
        if self._uv is None:
            from tgzr.libs.package_management.uv import uv_executable

            self._uv = uv_executable()
        return self._uv

    def commands(self, req: BuildRequest, folder: Path, indexes: Sequence[IndexRef]) -> list[list[str]]:
        lock = str(folder / "lock.txt")
        # The indexes exactly as the lock was resolved with them (resolve.index_args): uv keeps a
        # package on the first index that has it, so another order can look for a pinned version
        # on an index that lacks it. A lock naming no index must not fall back to uv's default
        # index (PyPI): no publisher policy ever accepted it (V3-D26): --no-index.
        from tgzr.libs.package_management.resolve import index_args as uv_index_args

        index_args = uv_index_args([ix.url for ix in indexes])
        if req.kind == "venv":
            venv = str(folder / "venv")
            cmds = []
            py = req.interpreter or f"{sys.version_info.major}.{sys.version_info.minor}"
            cmds.append([self.uv, "python", "install", py])
            cmds.append([self.uv, "venv", venv, "--python", py, "--no-project"])
            cmds.append([self.uv, "pip", "sync", "--require-hashes", "--python", venv, *index_args, lock])
            return cmds
        if not req.interpreter:
            raise BuildFailed("A --target build needs the DCC's Python executable.")
        site = str(folder / "site")
        return [
            [
                self.uv,
                "pip",
                "install",
                "--target",
                site,
                "--python",
                req.interpreter,
                "--no-deps",
                "--require-hashes",
                *index_args,
                "-r",
                lock,
            ]
        ]

    def build(self, req: BuildRequest, folder: Path, env: Mapping[str, str], progress: Progress) -> None:
        log = folder / "build.log"
        indexes = lock_indexes(req.lock_text)
        for cmd in self.commands(req, folder, indexes):
            progress(" ".join(Path(cmd[0]).stem if i == 0 else c for i, c in enumerate(cmd[:4])))
            code = self.runner(cmd, env, log)
            if code != 0:
                details = log.read_text(encoding="utf-8", errors="replace")[-4000:]
                raise BuildFailed(plain_error(details), details, log)


def _size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


class EnvStore:
    """The store under ``<home>/envs``."""

    def __init__(
        self,
        root: Path,
        *,
        builder: UvBuilder | Any | None = None,
        policy: PublisherPolicy | None = None,
        credentials: CredentialLookup = keyring_credentials,
        lock_timeout: float = 3600,
    ) -> None:
        self.root = root
        self.builder = builder if builder is not None else UvBuilder()
        self.policy: PublisherPolicy = policy if policy is not None else AcceptAll()
        self.credentials = credentials
        self.lock_timeout = lock_timeout

    # -- layout ---------------------------------------------------------------

    def folder(self, lock_hash: str) -> Path:
        if not _HASH.match(lock_hash):
            raise ValueError(f"not a lock hash: {lock_hash!r}")
        return self.root / lock_hash[:2] / lock_hash

    def _lock(self, lock_hash: str) -> FileLock:
        folder = self.folder(lock_hash)
        folder.parent.mkdir(parents=True, exist_ok=True)
        return FileLock(str(folder.parent / f"{lock_hash}.lock"), timeout=self.lock_timeout)

    @property
    def pins_file(self) -> Path:
        return self.root / "pins.json"

    # -- reading --------------------------------------------------------------

    def get(self, lock_hash: str) -> EnvInfo | None:
        folder = self.folder(lock_hash)
        try:
            data = read_json(folder / "env.json")
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        known = {k: v for k, v in data.items() if k in EnvInfo.__dataclass_fields__}  # type: ignore[attr-defined]
        try:
            return EnvInfo(lock_hash=lock_hash, path=folder, **known)
        except TypeError:
            return None

    def all(self) -> list[EnvInfo]:
        found: list[EnvInfo] = []
        if not self.root.is_dir():
            return found
        for prefix in sorted(self.root.iterdir()):
            if not prefix.is_dir() or len(prefix.name) != 2:
                continue
            for folder in sorted(prefix.iterdir()):
                if folder.is_dir() and _HASH.match(folder.name):
                    info = self.get(folder.name)
                    if info is not None:
                        found.append(info)
        return found

    def total_size(self) -> int:
        return sum(e.size for e in self.all())

    # -- pins -----------------------------------------------------------------

    def pins(self) -> set[str]:
        try:
            data = read_json(self.pins_file)
        except ValueError:
            data = None
        return set(data) if isinstance(data, list) else set()

    def pin(self, lock_hash: str, pinned: bool = True) -> None:
        self.folder(lock_hash)  # validates
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.root / "pins.json.lock")):
            pins = self.pins()
            (pins.add if pinned else pins.discard)(lock_hash)
            write_json(self.pins_file, sorted(pins))

    # -- using ----------------------------------------------------------------

    def touch(self, lock_hash: str) -> None:
        """Record a use (``last_used_at``)."""
        info = self.get(lock_hash)
        if info is not None and info.ready:
            write_json(info.path / "env.json", replace(info, last_used_at=_now()).to_json())

    def ensure(self, req: BuildRequest, progress: Progress = lambda _msg: None) -> EnvInfo:
        """The ready environment for ``req.lock_hash``, built first if missing
        or failed. Raises :class:`BuildFailed` or ``PolicyRefused``."""
        info = self.get(req.lock_hash)
        if info is not None and info.ready:
            self.touch(req.lock_hash)
            return self.get(req.lock_hash) or info
        progress(f"waiting for the build lock of {req.lock_hash[:12]}")
        with self._lock(req.lock_hash):
            info = self.get(req.lock_hash)
            if info is not None and info.ready:  # another request built it meanwhile
                progress("built by another request")
                self.touch(req.lock_hash)
                return self.get(req.lock_hash) or info
            return self._build(req, progress)

    def _build(self, req: BuildRequest, progress: Progress) -> EnvInfo:
        indexes = lock_indexes(req.lock_text)
        others = lock_other_sources(req.lock_text)
        if others:
            raise PolicyRefused(
                f"{req.what} of {req.org or 'this org'} has a lock that installs from {others[0]}, outside any "
                "package index: refused (an org's locks only name its trusted indexes)",
                IndexRef("direct", others[0]),
            )
        self.policy.check(indexes, org=req.org or "this org", what=req.what)
        folder = self.folder(req.lock_hash)
        if folder.exists():  # a failed or interrupted build: start again
            for child in folder.iterdir():
                if child.name != "build.log":
                    shutil.rmtree(child) if child.is_dir() else child.unlink()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "lock.txt").write_text(req.lock_text, encoding="utf-8", newline="\n")
        log = folder / "build.log"
        log.write_text(f"# build of {req.lock_hash} ({req.kind}) at {_now()}\n", encoding="utf-8")
        progress(f"building {req.kind} environment {req.lock_hash[:12]}")
        base = EnvInfo(
            lock_hash=req.lock_hash,
            path=folder,
            kind=req.kind,
            interpreter=req.interpreter,
            status="failed",
            org=req.org,
            spec_hash=req.spec_hash,
            target=dict(req.target),
            created_at=_now(),
        )
        started = time.monotonic()
        try:
            self.builder.build(req, folder, index_env(indexes, self.credentials), progress)
        except BuildFailed as e:
            e.log_path = log
            write_json(folder / "env.json", replace(base, error=str(e)).to_json())
            progress(f"failed: {e}")
            raise
        except Exception as e:  # noqa: BLE001 - recorded, then raised as a BuildFailed
            write_json(folder / "env.json", replace(base, error=plain_error(str(e))).to_json())
            raise BuildFailed(plain_error(str(e)), str(e), log) from e
        info = replace(base, status="ready", size=_size(folder), last_used_at=_now())
        write_json(folder / "env.json", info.to_json())  # last: now it is usable
        progress(f"ready in {time.monotonic() - started:.1f}s")
        return info

    def remove(self, lock_hash: str) -> None:
        with self._lock(lock_hash):
            folder = self.folder(lock_hash)
            env_json = folder / "env.json"
            if env_json.exists():
                env_json.unlink()  # first: it is no longer usable
            shutil.rmtree(folder, ignore_errors=True)
