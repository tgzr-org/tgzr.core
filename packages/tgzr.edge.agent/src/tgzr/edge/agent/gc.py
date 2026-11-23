"""Garbage collection of the environment store.

An environment is **kept** if any of these holds: in use by a tracked
process; pinned; used in the last ``ENV_KEEP_DAYS`` (default 30); the current
or previous UI environment of an org client. Others are removed least
recently used first while the store exceeds ``ENV_BUDGET_GB`` (default 20).
Failed builds hold no environment and are always removed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from .store import EnvInfo, EnvStore

__all__ = ["ENV_BUDGET_GB", "ENV_KEEP_DAYS", "GcResult", "collect", "keep_reasons"]

ENV_KEEP_DAYS = float(os.environ.get("TGZR_ENV_KEEP_DAYS", "30"))
ENV_BUDGET_GB = float(os.environ.get("TGZR_ENV_BUDGET_GB", "20"))


@dataclass
class GcResult:
    removed: list[str] = field(default_factory=list[str])
    kept: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    freed: int = 0
    total_after: int = 0

    def to_json(self) -> dict[str, object]:
        return {"removed": self.removed, "kept": self.kept, "freed": self.freed, "total_after": self.total_after}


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
