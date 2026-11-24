"""The agent's core, without HTTP: environments by lock hash, run in an
entity's context, offline contexts, tracked processes and GC
(requirements-and-environments.md "The agent").

Home layout it uses::

    <home>/agent/instance.json      # port and pid only (server.py)
    <home>/agent/locks/             # token refresh locks
    <home>/agent/ui/<org>.json      # UI environment chains
    <home>/agent/managing.json      # the managing org (managed.py)
    <home>/agent/publisher_*.json   # its cached publisher policy; approvals of unmanaged homes
    <home>/envs/...                 # the store (store.py)
    <home>/envs/contexts.json       # last context answer per (org, entity, profile, target)
"""

from __future__ import annotations

import json
import os
import platform
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from filelock import FileLock
from tgzr.edge.home_manager import pid_alive
from tgzr.edge.home_manager.home import read_json, write_json
from tgzr.libs.localserver import Principal, Secrets

from . import gc as _gc
from .broker import TokenBroker
from .clients import ClientManager
from .dcc import DccChoice, choose_dcc, context_params, dcc_name
from .managed import Connections, ManagedPolicy, Managing
from .org_api import ContextAnswer, OrgApi, OrgUnreachable
from .policy import PublisherPolicy
from .store import BuildRequest, EnvInfo, EnvStore, Progress, UvBuilder
from .ui_envs import UiEnvironments

__all__ = ["Agent", "Offline", "ProcessRecord", "RunPlan", "host_target", "traceparent"]

ENV_VARS = (
    "TGZR_ORG",
    "TGZR_CONTEXT",
    "TGZR_PROFILE",
    "TGZR_LOCK_HASH",
    "TGZR_AGENT_URL",
    "TGZR_AGENT_SECRET",
)


class Offline(Exception):
    """The org cannot be reached and there is no cached answer for this context."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def host_target() -> dict[str, str]:
    """This computer's target: ``python_platform`` as uv names it, and ``python_version``
    (this interpreter's; for python and farm profiles the spec's interpreter wins, and a DCC's
    own version replaces it)."""
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine, machine)
    if sys.platform == "win32":
        plat = f"{arch}-pc-windows-msvc"
    elif sys.platform == "darwin":
        plat = f"{arch}-apple-darwin"
    else:
        plat = f"{arch}-unknown-linux-gnu"
    return {"python_version": f"{sys.version_info.major}.{sys.version_info.minor}", "python_platform": plat}


def traceparent() -> str:
    """The current trace context (W3C ``traceparent``), or a new one."""
    try:
        from opentelemetry import propagate

        carrier: dict[str, str] = {}
        propagate.inject(carrier)
        if carrier.get("traceparent"):
            return carrier["traceparent"]
    except ImportError:
        pass
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


@dataclass
class ProcessRecord:
    id: str
    org: str
    entity_id: str
    profile: str
    lock_hash: str
    argv: list[str]
    started_at: str = field(default_factory=_now)
    pid: int | None = None
    secret: str = field(default="", repr=False)
    popen: subprocess.Popen[bytes] | None = field(default=None, repr=False)

    def alive(self) -> bool:
        if self.popen is not None:
            return self.popen.poll() is None
        return self.pid is not None and pid_alive(self.pid)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "pid": self.pid,
            "org": self.org,
            "entity_id": self.entity_id,
            "profile": self.profile,
            "lock_hash": self.lock_hash,
            "argv": self.argv,
            "started_at": self.started_at,
            "alive": self.alive(),
        }


@dataclass
class RunPlan:
    """What to spawn: the command, its environment (with its per-process
    secret) and where. ``note`` says when an offline answer was used."""

    record: ProcessRecord
    argv: list[str]
    env: dict[str, str]
    cwd: str | None
    env_info: EnvInfo
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.record.id,
            "argv": self.argv,
            "env": self.env,
            "cwd": self.cwd,
            "lock_hash": self.record.lock_hash,
            "note": self.note,
        }


class Agent:
    def __init__(
        self,
        home: Path,
        *,
        broker: TokenBroker | None = None,
        org_api: OrgApi | None = None,
        builder: UvBuilder | Any | None = None,
        policy: PublisherPolicy | None = None,
        secrets: Secrets | None = None,
        url: str = "",
        store: EnvStore | None = None,
    ) -> None:
        self.home = home
        self.agent_dir = home / "agent"
        self.broker = broker if broker is not None else TokenBroker(self.agent_dir / "locks")
        self.org_api = org_api if org_api is not None else OrgApi(self.broker.access_token, self.broker.invalidate)
        # Which org manages this home, and its publisher policy (V3-D26, managed.py).
        self.managing = Managing(self.agent_dir, lambda: self.clients.known_orgs())
        self.publisher_policy = ManagedPolicy(self.agent_dir, self.managing, self.org_api.publisher_policy)
        if policy is None:
            policy = self.publisher_policy
        self.store = store if store is not None else EnvStore(home / "envs", builder=builder, policy=policy)
        # Service connections declared by each org's edge requirements (cross-org.md).
        self.connections = Connections(lambda org: self.org_api.edge_requirements(org, self.clients.edge_params()))
        self.ui = UiEnvironments(self.agent_dir / "ui", self.store)
        self.secrets = secrets if secrets is not None else Secrets()
        self.url = url  # set by the server once it listens
        # Stops the server this agent runs in (set by ``serve``; ``POST /shutdown``).
        self.stop_server: Callable[[], None] | None = None
        self._processes: dict[str, ProcessRecord] = {}
        self._lock = threading.Lock()
        self.clients = ClientManager(self)  # managed org clients (desktop.md, M5)
        # DCC descriptors by name; None: the tgzr.dcc.descriptors entry points (dcc.md)
        self.dcc_descriptors: Mapping[str, Any] | None = None

    # -- contexts -------------------------------------------------------------

    @property
    def contexts_file(self) -> Path:
        return self.home / "envs" / "contexts.json"

    @staticmethod
    def _context_key(org: str, entity_id: str, profile: str, target: Mapping[str, Any]) -> str:
        return json.dumps([org.rstrip("/"), entity_id, profile, dict(target)], sort_keys=True)

    def _cache_context(self, key: str, answer: ContextAnswer) -> None:
        self.contexts_file.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.contexts_file) + ".lock"):
            try:
                data: Any = read_json(self.contexts_file)
            except ValueError:
                data = None
            data = data if isinstance(data, dict) else {}
            data[key] = {"answer": answer.to_json(), "resolved_at": _now()}
            write_json(self.contexts_file, data)

    def _cached_context(self, key: str) -> tuple[ContextAnswer, str] | None:
        try:
            data: Any = read_json(self.contexts_file)
        except ValueError:
            return None
        entry = data.get(key) if isinstance(data, dict) else None
        if not isinstance(entry, dict) or "answer" not in entry:
            return None
        return ContextAnswer.from_json(entry["answer"]), str(entry.get("resolved_at", "?"))

    def context(
        self,
        org: str,
        entity_id: str,
        profile: str = "python",
        *,
        target: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> tuple[ContextAnswer, str]:
        """The org's answer for this context and a note ("" online; the
        offline sentence when the cached answer was used)."""
        target = dict(target) if target is not None else host_target()
        key = self._context_key(org, entity_id, profile, target)
        params = {"entity_id": entity_id, "profile": profile, "target": target, **(extra or {})}
        try:
            answer = self.org_api.context(org, params)
        except OrgUnreachable as e:
            cached = self._cached_context(key)
            if cached is None:
                raise Offline(
                    f"{org} cannot be reached and this context was never resolved on this computer, "
                    f"so there is no environment to use ({e})"
                ) from e
            answer, when = cached
            return answer, f"offline: using the environment resolved on {when}"
        self._cache_context(key, answer)
        return answer, ""

    # -- environments -----------------------------------------------------------

    def ensure(
        self,
        org: str,
        lock_hash: str,
        *,
        kind: str = "venv",
        interpreter: str = "",
        spec_hash: str = "",
        target: Mapping[str, Any] | None = None,
        lock_text: str | None = None,
        what: str = "This environment",
        progress: Progress = lambda _m: None,
    ) -> EnvInfo:
        """The ready environment for ``lock_hash``, fetching the lock from the org if needed."""
        info = self.store.get(lock_hash)
        if info is not None and info.ready:
            self.store.touch(lock_hash)
            return info
        if lock_text is None:
            progress(f"fetching lock {lock_hash[:12]} from {org}")
            lock_text = self.org_api.lock(org, lock_hash)
        req = BuildRequest(
            lock_hash=lock_hash,
            lock_text=lock_text,
            kind="target" if kind == "target" else "venv",
            interpreter=interpreter,
            org=org,
            spec_hash=spec_hash,
            target=dict(target or {}),
            what=what,
        )
        return self.store.ensure(req, progress)

    def ensure_context(
        self,
        org: str,
        entity_id: str,
        profile: str = "python",
        *,
        dcc: Mapping[str, Any] | None = None,
        progress: Progress = lambda _m: None,
        known: tuple[ContextAnswer, str] | None = None,
    ) -> tuple[ContextAnswer, EnvInfo, str]:
        target = host_target()
        extra: dict[str, Any] = context_params(dcc, target) if dcc else {}
        answer, note = known if known is not None else self.context(org, entity_id, profile, target=target, extra=extra)
        if note:
            progress(note)
        kind = "target" if dcc else "venv"
        interpreter = str(dcc["python"]) if dcc else answer.interpreter
        try:
            info = self.ensure(
                org,
                answer.lock_hash,
                kind=kind,
                interpreter=interpreter,
                spec_hash=answer.spec_hash,
                target=target,
                what=f"{entity_id} ({profile})",
                progress=progress,
            )
        except OrgUnreachable as e:
            raise Offline(f"{note or 'offline'}, and its environment {answer.lock_hash[:12]} is not built here") from e
        return answer, info, note

    def environments(self) -> list[dict[str, Any]]:
        pins, in_use, ui = self.store.pins(), self.in_use(), self.ui.protected()
        rows: list[dict[str, Any]] = []
        for env in self.store.all():
            row = env.summary()
            row.update(pinned=env.lock_hash in pins, in_use=env.lock_hash in in_use, ui=env.lock_hash in ui)
            rows.append(row)
        return rows

    def gc(self, *, budget_gb: float | None = None, dry_run: bool = False) -> _gc.GcResult:
        return _gc.collect(
            self.store,
            in_use=self.in_use(),
            ui=self.ui.protected(),
            budget_gb=_gc.ENV_BUDGET_GB if budget_gb is None else budget_gb,
            dry_run=dry_run,
        )

    # -- processes --------------------------------------------------------------

    def in_use(self) -> set[str]:
        return {p.lock_hash for p in self.processes() if p.alive()}

    def processes(self) -> list[ProcessRecord]:
        with self._lock:
            records = list(self._processes.values())
        for record in records:
            if record.pid is not None and not record.alive():
                with self._lock:
                    self._processes.pop(record.id, None)
                self.secrets.revoke(record.secret)
        with self._lock:
            return list(self._processes.values())

    def prepare_run(
        self,
        org: str,
        entity_id: str,
        profile: str,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        dcc: Mapping[str, Any] | None = None,
        progress: Progress = lambda _m: None,
    ) -> RunPlan:
        """Context query, ensure, then the command and environment to spawn.
        The process is tracked from here (its secret is live); :meth:`attach`
        gives its pid when the caller spawns it."""
        choice: DccChoice | None = None
        name = dcc_name(profile, dcc)
        if name:
            # dcc.md "Launching": probe the chosen install, ask the org with its target and provided set
            choice = choose_dcc(self, org, entity_id, profile, name, progress=progress)
            dcc = choice.mapping
        elif not argv:
            raise ValueError("nothing to run: argv is empty")
        answer, info, note = self.ensure_context(
            org, entity_id, profile, dcc=dcc, progress=progress, known=choice.answer if choice else None
        )
        child_env = dict(os.environ)
        for name, value in answer.env.items():
            if value is None:
                child_env.pop(name, None)
            else:
                child_env[name] = value
        child_env.update(env or {})
        command = list(argv)
        if info.kind == "venv" and info.python is not None:
            bindir = str(info.python.parent)
            child_env["VIRTUAL_ENV"] = str(info.env_path)
            child_env["PATH"] = bindir + os.pathsep + child_env.get("PATH", "")
            child_env.pop("PYTHONHOME", None)
            if command[0] in ("python", "python3", "python.exe"):
                command[0] = str(info.python)
        elif info.kind == "target" and choice is not None:
            # dcc.md: the DCC's executable with the bootstrap, copied next to the environment
            command, launch_env = choice.launch(info, [Path(a) for a in argv])
            child_env.update(launch_env)
        elif info.kind == "target":
            # A bare embedded interpreter given by path (no descriptor): PYTHONPATH.
            child_env["PYTHONPATH"] = os.pathsep.join(
                p for p in (str(info.env_path), child_env.get("PYTHONPATH", "")) if p
            )
            if dcc and dcc.get("executable") and command[0] in ("dcc", "python"):
                command[0] = str(dcc["executable"])
        record = ProcessRecord(
            id=secrets.token_hex(8),
            org=org.rstrip("/"),
            entity_id=entity_id,
            profile=profile,
            lock_hash=info.lock_hash,
            argv=command,
        )
        record.secret = self.secrets.add(
            Principal("process", name=record.id, attrs={"org": record.org, "lock_hash": info.lock_hash})
        )
        child_env.update(
            {
                "TGZR_ORG": record.org,
                "TGZR_CONTEXT": entity_id,
                "TGZR_PROFILE": profile,
                "TGZR_LOCK_HASH": info.lock_hash,
                "TGZR_AGENT_URL": self.url,
                "TGZR_AGENT_SECRET": record.secret,
                "traceparent": traceparent(),
            }
        )
        with self._lock:
            self._processes[record.id] = record
        return RunPlan(record=record, argv=command, env=child_env, cwd=cwd, env_info=info, note=note)

    def attach(self, record_id: str, pid: int) -> ProcessRecord:
        with self._lock:
            record = self._processes[record_id]
            record.pid = pid
            return record

    def spawn(self, plan: RunPlan) -> ProcessRecord:
        popen = subprocess.Popen(plan.argv, env=plan.env, cwd=plan.cwd, stdin=subprocess.DEVNULL)
        plan.record.popen = popen
        plan.record.pid = popen.pid
        return plan.record

    def run(self, org: str, entity_id: str, profile: str, argv: Sequence[str], **kw: Any) -> tuple[ProcessRecord, str]:
        """``POST /run``: prepare and spawn. Returns the record and the offline note."""
        plan = self.prepare_run(org, entity_id, profile, argv, **kw)
        return self.spawn(plan), plan.note

    def wait_all(self, timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        for record in self.processes():
            if record.popen is not None:
                record.popen.wait(max(0.1, deadline - time.monotonic()))
