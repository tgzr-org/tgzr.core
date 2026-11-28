"""Garbage collection of the environment store.

An environment is **kept** if any of these holds: in use by a tracked
process; pinned; used in the last ``ENV_KEEP_DAYS`` (default 30); the current
or previous UI environment of an org client. Others are removed least
recently used first while the store exceeds ``ENV_BUDGET_GB`` (default 20).
Failed builds hold no environment and are always removed.

Run folders (``<home>/agent/runs/<id>``, V3-D52) go with the same GC:
:func:`collect_runs` removes those of runs ended more than ``RUN_KEEP_DAYS``
ago (default 30) and keeps only the last ``RUN_LOG_MAX_MB`` (default 10) of a
longer output log of an ended run: the end holds the traceback.
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .store import EnvInfo, EnvStore

__all__ = [
    "ENV_BUDGET_GB",
    "ENV_KEEP_DAYS",
    "RUN_KEEP_DAYS",
    "RUN_LOG_MAX_MB",
    "GcResult",
    "collect",
    "collect_runs",
    "keep_reasons",
]

ENV_KEEP_DAYS = float(os.environ.get("TGZR_ENV_KEEP_DAYS", "30"))
ENV_BUDGET_GB = float(os.environ.get("TGZR_ENV_BUDGET_GB", "20"))
RUN_KEEP_DAYS = float(os.environ.get("TGZR_RUN_KEEP_DAYS", "30"))
RUN_LOG_MAX_MB = float(os.environ.get("TGZR_RUN_LOG_MAX_MB", "10"))


@dataclass
class GcResult:
    removed: list[str] = field(default_factory=list[str])
    kept: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    freed: int = 0
    total_after: int = 0
    runs_removed: list[str] = field(default_factory=list[str])

    def to_json(self) -> dict[str, object]:
        return {
            "removed": self.removed,
            "kept": self.kept,
            "freed": self.freed,
            "total_after": self.total_after,
            "runs_removed": self.runs_removed,
        }


def keep_reasons(
    env: EnvInfo,
    *,
    in_use: Iterable[str] = (),
    pinned: Iterable[str] = (),
    ui: Iterable[str] = (),
    keep_days: float = ENV_KEEP_DAYS,
    now: float | None = None,
) -> list[str]:
    now = time.time() if now is None else now
    reasons: list[str] = []
    if env.lock_hash in set(in_use):
        reasons.append("in use")
    if env.lock_hash in set(pinned):
        reasons.append("pinned")
    if env.lock_hash in set(ui):
        reasons.append("UI environment")
    if env.ready and now - env.last_used < keep_days * 86400:
        reasons.append("recent")
    return reasons


def collect(
    store: EnvStore,
    *,
    in_use: Iterable[str] = (),
    ui: Iterable[str] = (),
    keep_days: float = ENV_KEEP_DAYS,
    budget_gb: float = ENV_BUDGET_GB,
    now: float | None = None,
    dry_run: bool = False,
) -> GcResult:
    in_use, ui, pinned = set(in_use), set(ui), store.pins()
    envs = store.all()
    result = GcResult()
    total = sum(e.size for e in envs)
    budget = budget_gb * 1024**3
    removable: list[EnvInfo] = []
    for env in envs:
        reasons = keep_reasons(env, in_use=in_use, pinned=pinned, ui=ui, keep_days=keep_days, now=now)
        if reasons:
            result.kept[env.lock_hash] = reasons
        elif not env.ready:
            removable.insert(0, env)  # failed builds go first, whatever the budget
        else:
            removable.append(env)
    failed = [e for e in removable if not e.ready]
    ready = sorted((e for e in removable if e.ready), key=lambda e: e.last_used)
    for env in failed:
        _remove(store, env, result, dry_run)
    for env in ready:
        if total <= budget:
            result.kept[env.lock_hash] = ["within budget"]
            continue
        _remove(store, env, result, dry_run)
        total -= env.size
    result.total_after = total
    return result


def _remove(store: EnvStore, env: EnvInfo, result: GcResult, dry_run: bool) -> None:
    if not dry_run:
        store.remove(env.lock_hash)
    result.removed.append(env.lock_hash)
    result.freed += env.size


def collect_runs(
    runs_dir: Path,
    *,
    running: Iterable[str] = (),
    keep_days: float = RUN_KEEP_DAYS,
    log_max_mb: float = RUN_LOG_MAX_MB,
    now: float | None = None,
    dry_run: bool = False,
) -> list[str]:
    """Remove the folders of runs ended more than ``keep_days`` ago (by their
    last change) and trim the long logs of ended runs to their end. ``running``:
    the ids of runs still going, never touched. Returns the removed ids."""
    now = time.time() if now is None else now
    running = set(running)
    removed: list[str] = []
    if not runs_dir.is_dir():
        return removed
    limit = int(log_max_mb * 1024**2)
    for folder in sorted(runs_dir.iterdir()):
        if not folder.is_dir() or folder.name in running:
            continue
        files = [f for f in folder.iterdir() if f.is_file()]
        last = max((f.stat().st_mtime for f in files), default=folder.stat().st_mtime)
        if now - last > keep_days * 86400:
            removed.append(folder.name)
            if not dry_run:
                shutil.rmtree(folder, ignore_errors=True)
            continue
        log = folder / "output.log"
        if not dry_run and log.is_file() and log.stat().st_size > limit:
            _keep_tail(log, limit)
    return removed


def _keep_tail(log: Path, limit: int) -> None:
    with log.open("rb") as f:
        f.seek(-limit, os.SEEK_END)
        tail = f.read()
    log.write_bytes(b"[tgzr: the start of this log was removed to keep its last %d MB]\n" % (limit // 1024**2) + tail)
