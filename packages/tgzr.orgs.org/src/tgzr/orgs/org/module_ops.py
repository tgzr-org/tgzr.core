"""Module changes requested from a running org (D47).

A running org cannot install, upgrade or uninstall a module in place: the
registry, the per-command routes and OpenAPI are built at startup, and
migrations must not race the org's own projection runner. So the change is
handed to the supervisor (:mod:`tgzr.orgs.org.supervisor`), the parent
process of ``tgzr.orgs.org run``, through two files in the org project:

* ``.tgzr/module-op.json``: the one pending request, written atomically by
  the org (the built-in ``org`` module's reaction to
  ``org.ModuleChange.Requested``). Then the org sends ``SIGUSR1`` to the
  supervisor (``TGZR_ORG_SUPERVISOR_PID``); on Windows, which has no
  ``SIGUSR1``, the supervisor watches for the file instead.
* ``.tgzr/module-ops.jsonl``: one result per line, appended by the
  supervisor once it stopped the org, ran the installer (backup, resolve,
  check, migrate, rollback) and before it starts the org again.

A request whose id is already in the history is never applied twice.
"""

from __future__ import annotations

import json
import os
import re
import signal
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from tgzr.orgs.org.settings import OrgSettings

SUPERVISOR_ENV = "TGZR_ORG_SUPERVISOR_PID"
STATE_DIR = ".tgzr"
REQUEST_FILE = "module-op.json"
HISTORY_FILE = "module-ops.jsonl"

Op = Literal["install", "upgrade", "uninstall", "pin"]


# One requirement of a list: a name, its extras, its version specifiers (spaces allowed inside).
_VERSION = r"(?:===|==|~=|!=|<=|>=|<|>)\s*[^\s,;\[\]]+"
_REQUIREMENT = re.compile(
    rf"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\s*\[[^\]]*\])?(?:\s*{_VERSION}(?:\s*,\s*{_VERSION})*)?"
)
_SEPARATOR = re.compile(r"[\s,]*")


def split_requirements(text: str) -> list[str]:
    """The requirements in ``text``, separated by spaces, commas or lines: ``"a, b>=1,<2 c[x]"``
    is ``a``, ``b>=1,<2`` and ``c[x]``. A line that is not such a list (a path, a URL, a marker)
    is one requirement, checked by the caller."""
    out: list[str] = []
    for line in filter(None, (ln.strip().strip(",").strip() for ln in text.splitlines())):
        found: list[str] = []
        pos = 0
        while pos < len(line):
            m = _REQUIREMENT.match(line, pos)
            end = m.end() if m else pos
            if m is None or (end < len(line) and line[end] not in ", \t"):
                found = [line]
                break
            found.append(m.group())
            pos = _SEPARATOR.match(line, end).end()  # type: ignore[union-attr]
        out += found
    return list(dict.fromkeys(out))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ModuleOp:
    """One requested change. ``requirement`` is what ``uv add`` gets (install
    and upgrade; several, one per line, are installed together); ``distribution`` is what ``uv remove`` gets (uninstall)."""

    id: str
    op: Op
    requirement: str | None = None
    namespace: str | None = None
    distribution: str | None = None
    index: str | None = None
    actor: str = ""
    requested_at: str = field(default_factory=_now)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ModuleOp:
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__ if k in d})

    def describe(self) -> str:
        if self.op == "uninstall":
            return f"uninstall {self.namespace} ({self.distribution})"
        if self.op == "pin":
            return "pin the modules to their publishers' main indexes"
        return f"{self.op} {', '.join(split_requirements(self.requirement or ''))}"


@dataclass(frozen=True)
class OpResult:
    id: str
    ok: bool
    request: dict[str, Any]
    log: list[str] = field(default_factory=list)
    error: str | None = None
    backup: str | None = None
    started_at: str = ""
    finished_at: str = field(default_factory=_now)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> OpResult:
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


class ModuleOps:
    """The request and history files of one org project."""

    def __init__(self, project_dir: str | Path):
        self.dir = Path(project_dir).resolve() / STATE_DIR
        self.request_path = self.dir / REQUEST_FILE
        self.history_path = self.dir / HISTORY_FILE

    def pending(self) -> ModuleOp | None:
        try:
            return ModuleOp.from_dict(json.loads(self.request_path.read_text()))
        except FileNotFoundError:
            return None

    def submit(self, op: ModuleOp) -> bool:
        """Write the request (atomically). False if this request was already
        applied or another one is pending (the caller then does nothing)."""
        if op.id in self.done_ids():
            return False
        current = self.pending()
        if current is not None:
            return current.id == op.id
        self.dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".module-op-", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(op), f, indent=2)
        os.replace(tmp, self.request_path)
        return True

    def clear_request(self, op_id: str) -> None:
        current = self.pending()
        if current is not None and current.id == op_id:
            self.request_path.unlink(missing_ok=True)

    def history(self, limit: int | None = None) -> list[OpResult]:
        """Results, newest first."""
        try:
            lines = self.history_path.read_text().splitlines()
        except FileNotFoundError:
            return []
        out = [OpResult.from_dict(json.loads(line)) for line in reversed(lines) if line.strip()]
        return out[:limit] if limit else out

    def done_ids(self) -> set[str]:
        return {r.id for r in self.history()}

    def append_result(self, result: OpResult) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.history_path.open("a") as f:
            f.write(json.dumps(asdict(result)) + "\n")


# -- the supervisor, from inside the org ----------------------------------------------


def supervisor_pid() -> int | None:
    """The supervisor's pid when this org runs under ``tgzr.orgs.org run``."""
    raw = os.environ.get(SUPERVISOR_ENV, "")
    return int(raw) if raw.isdigit() else None


def notify_supervisor() -> None:
    """Wake the supervisor. Without SIGUSR1 (Windows) it watches for the
    request file on its own, so there is nothing to send."""
    pid = supervisor_pid()
    if pid is None:
        raise RuntimeError("this org does not run under a supervisor ('tgzr.orgs.org run')")
    if hasattr(signal, "SIGUSR1"):
        os.kill(pid, signal.SIGUSR1)


# -- applying a request (in the supervisor, while the org is stopped) -------------------


def apply(settings: OrgSettings, op: ModuleOp) -> OpResult:
    """Run the installer for ``op``. Never raises: failures are results."""
    from tgzr.orgs.org.installer import InstallError, install, pin, uninstall

    started = _now()
    try:
        if op.op == "uninstall":
            if not (op.namespace and op.distribution):
                raise InstallError("uninstall needs a namespace and a distribution")
            report = uninstall(settings, op.namespace, op.distribution)
        elif op.op == "pin":
            report = pin(settings)
        else:
            if not op.requirement:
                raise InstallError(f"{op.op} needs a requirement")
            report = install(settings, split_requirements(op.requirement), upgrade=op.op == "upgrade", index=op.index)
    except InstallError as e:
        return OpResult(op.id, False, asdict(op), error=str(e), started_at=started)
    except Exception as e:  # never leave a request half-handled in the supervisor
        return OpResult(op.id, False, asdict(op), error=f"{type(e).__name__}: {e}", started_at=started)
    return OpResult(
        op.id,
        True,
        asdict(op),
        log=[line for line in report.log if line],
        backup=str(report.backup) if report.backup else None,
        started_at=started,
    )
