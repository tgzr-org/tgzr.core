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
import re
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
from .dcc import DccChoice, choose_dcc, choose_dcc_for_lock, context_params, dcc_name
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


def lock_target(lock_text: str) -> tuple[str, str] | None:
    """The Python minor version and platform a lock was resolved for (its
    ``# target:`` header line), or None."""
    for line in lock_text.splitlines():
        if line.startswith("# target:"):
            parts = line[len("# target:") :].split()
            if len(parts) >= 2:
                return ".".join(parts[0].split(".")[:2]), parts[1]
            return None
        if line and not line.startswith("#"):
            break
    return None


def lock_python(lock_text: str) -> str:
    """The Python minor version of :func:`lock_target`, or ""."""
    target = lock_target(lock_text)
    return target[0] if target else ""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _own_group() -> dict[str, Any]:
    """Popen arguments starting a run in its own process group (V3-D61): terminating it
    then ends the processes it started too, and never the agent."""
    if sys.platform == "win32":  # pragma: no cover
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _terminate_tree(pid: int, *, group: bool, force: bool) -> None:
    """Ask the run ``pid`` (and, with ``group``, every process of its group) to end;
    ``force`` kills them."""
    if sys.platform == "win32":  # pragma: no cover
        argv = ["taskkill", "/PID", str(pid)] + (["/T"] if group else []) + (["/F"] if force else [])
        subprocess.run(argv, capture_output=True, check=False, creationflags=subprocess.CREATE_NO_WINDOW)
        return
    import signal

    sig = signal.SIGKILL if force else signal.SIGTERM
    try:
        if group:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


TERMINATE_GRACE = 5.0  # seconds a terminated run has to end before it is killed
OUTPUT_CHUNK = 256 * 1024  # the most output bytes one read returns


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


ENTRY_RE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_][\w.]*$")
RUN_ID_RE = re.compile(r"^[0-9a-f]{16}$")


@dataclass
class ProcessRecord:
    """A run the agent prepared. Runs with a folder (``<home>/agent/runs/<id>``)
    keep their record there: ``record.json``, the captured output
    (``output.log``), the entry's result (``result.json``) and its end
    (``status.json``, written by the entry runner itself), so the end survives
    an agent restart (V3-D52)."""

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
    background: bool = False
    entry: str | None = None
    run_dir: Path | None = None
    ended_at: str | None = None
    exit_code: int | None = None
    # What the run is, for people (V3-D61): {"app": "Blender", "version": "5.3", "files": "..."}
    label: dict[str, str] = field(default_factory=dict[str, str])
    group: bool = False  # started in its own process group: terminating it ends the whole tree
    terminated: bool = False  # ended by a terminate request

    def alive(self) -> bool:
        if self.ended_at is not None:
            return False
        if self.popen is not None:
            return self.popen.poll() is None
        return self.pid is not None and pid_alive(self.pid)

    def _path(self, name: str) -> Path | None:
        return self.run_dir / name if self.run_dir is not None else None

    @property
    def output_path(self) -> Path | None:
        return self._path("output.log")

    @property
    def result_path(self) -> Path | None:
        return self._path("result.json")

    @property
    def status_path(self) -> Path | None:
        return self._path("status.json")

    def refresh_end(self) -> bool:
        """Record the end when it is known (the process we spawned ended, or the
        entry runner wrote its status); True when it changed."""
        if self.exit_code is not None:
            return False
        try:
            status = read_json(self.status_path) if self.status_path is not None else None
        except ValueError:  # being written
            status = None
        if isinstance(status, dict) and isinstance(status.get("exit_code"), int):
            self.exit_code = int(status["exit_code"])
            self.ended_at = str(status.get("ended_at") or _now())
            return True
        if self.popen is not None and self.popen.poll() is not None:
            self.exit_code = self.popen.returncode
            self.ended_at = _now()
            return True
        return False

    def end(self, exit_code: int) -> None:
        if self.exit_code is None:
            self.exit_code = exit_code
            self.ended_at = _now()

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
            "background": self.background,
            "entry": self.entry,
            "ended_at": self.ended_at,
            "exit_code": self.exit_code,
            "output": str(self.output_path) if self.output_path is not None else None,
            "result": str(self.result_path) if self.result_path is not None else None,
            "label": dict(self.label),
            "group": self.group,
            "terminated": self.terminated,
        }

    def save(self) -> None:
        if self.run_dir is not None:
            data = self.to_json()
            data.pop("alive")
            write_json(self.run_dir / "record.json", data)

    @classmethod
    def load(cls, run_dir: Path) -> ProcessRecord | None:
        try:
            data = read_json(run_dir / "record.json")
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        record = cls(
            id=str(data["id"]),
            org=str(data.get("org", "")),
            entity_id=str(data.get("entity_id", "")),
            profile=str(data.get("profile", "")),
            lock_hash=str(data.get("lock_hash", "")),
            argv=list(data.get("argv") or []),
            started_at=str(data.get("started_at", "")),
            pid=data.get("pid"),
            background=bool(data.get("background")),
            entry=data.get("entry"),
            run_dir=run_dir,
            ended_at=data.get("ended_at"),
            exit_code=data.get("exit_code"),
            label={str(k): str(v) for k, v in (data.get("label") or {}).items()},
            group=bool(data.get("group")),
            terminated=bool(data.get("terminated")),
        )
        record.refresh_end()
        return record


@dataclass
class RunPlan:
    """What to spawn: the command, its environment (with its per-process
    secret) and where. ``note`` says when an offline answer was used."""

    record: ProcessRecord
    argv: list[str]
    env: dict[str, str]
    cwd: str | None
    env_info: EnvInfo | None  # None: a generic run (V3-D61)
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
        # Tests only: the launcher catalog without a launchers environment, (org, entity_id) -> catalog.
        # Otherwise it comes from the context's `launchers` profile (V3-D60, dcc.py).
        self.launcher_catalog_override: Callable[[str, str | None], Any] | None = None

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
        token: str | None = None,
    ) -> EnvInfo:
        """The ready environment for ``lock_hash``, fetching the lock from the org if
        needed (with ``token``, a farm job's, instead of the broker's)."""
        info = self.store.get(lock_hash)
        if info is not None and info.ready:
            self.store.touch(lock_hash)
            return info
        if lock_text is None:
            progress(f"fetching lock {lock_hash[:12]} from {org}")
            lock_text = self.org_api.lock(org, lock_hash, token=token)
        if kind != "target" and not interpreter:
            interpreter = lock_python(lock_text)  # built by lock hash alone (a farm job): the lock's Python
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
        result = _gc.collect(
            self.store,
            in_use=self.in_use(),
            ui=self.ui.protected(),
            budget_gb=_gc.ENV_BUDGET_GB if budget_gb is None else budget_gb,
            dry_run=dry_run,
        )
        running = {p.id for p in self.processes() if p.alive()}
        result.runs_removed = _gc.collect_runs(self.runs_dir, running=running, dry_run=dry_run)
        return result

    # -- processes --------------------------------------------------------------

    def in_use(self) -> set[str]:
        return {p.lock_hash for p in self.processes() if p.alive()}

    def processes(self) -> list[ProcessRecord]:
        with self._lock:
            records = list(self._processes.values())
        for record in records:
            if record.pid is not None and not record.alive():
                if record.refresh_end():
                    record.save()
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
        background: bool = False,
        entry: str | None = None,
        lock_hash: str | None = None,
        job_token: str | None = None,
    ) -> RunPlan:
        """Context query, ensure, then the command and environment to spawn.
        The process is tracked from here (its secret is live); :meth:`attach`
        gives its pid when the caller spawns it.

        ``background``: a DCC without its window. ``entry``
        (``package.module:function``, V3-D52): inside a DCC, called after the
        plugins load; in the ``python`` and ``farm:`` profiles, run instead of a
        command (``argv`` are its arguments). ``lock_hash``: run in that
        environment, not the context's current one (a farm job runs in the lock hash
        it was submitted with); the spec's environment variables then come from the
        context only if its lock is the same. ``job_token`` (with ``lock_hash``): a
        farm node without a member's sign-in: the lock is fetched with the job's
        token (V3-D33) and a DCC install is chosen from the lock's header."""
        if entry is not None and not ENTRY_RE.match(entry):
            raise ValueError(f"entry {entry!r}: expected 'package.module:function'")
        choice: DccChoice | None = None
        name = dcc_name(profile, dcc)
        if name and lock_hash and job_token:
            lock_text = self.org_api.lock(org, lock_hash, token=job_token)
            choice = choose_dcc_for_lock(self, org, name, lock_text, what=f"job {lock_hash[:12]}", progress=progress)
            dcc = choice.mapping
        elif name:
            # dcc.md "Launching": the launchers' catalog, then the org with the install's target and provided set
            choice = choose_dcc(self, org, entity_id, profile, name, progress=progress)
            dcc = choice.mapping
        elif not argv and entry is None:
            raise ValueError("nothing to run: argv is empty")
        if lock_hash:
            info = self.ensure(
                org,
                lock_hash,
                kind="target" if dcc else "venv",
                interpreter=str(dcc["python"]) if dcc else "",
                target=host_target(),
                what=f"{entity_id} ({profile}, lock {lock_hash[:12]})",
                progress=progress,
                token=job_token,
            )
            known = choice.answer if choice else None
            answer = known[0] if known is not None and known[0].lock_hash == lock_hash else None
            note = ""
        else:
            answer, info, note = self.ensure_context(
                org, entity_id, profile, dcc=dcc, progress=progress, known=choice.answer if choice else None
            )
        child_env = dict(os.environ)
        for name, value in answer.env.items() if answer is not None else ():
            if value is None:
                child_env.pop(name, None)
            else:
                child_env[name] = value
        child_env.update(env or {})
        command = list(argv)
        if entry is not None and choice is None:
            # python / farm: the entry runner of tgzr.orgs.connect (the tool depends on it, V3-D54)
            command = ["python", "-m", "tgzr.orgs.connect.entry", "--entry", entry, *argv]
        if info.kind == "venv" and info.python is not None:
            bindir = str(info.python.parent)
            child_env["VIRTUAL_ENV"] = str(info.env_path)
            child_env["PATH"] = bindir + os.pathsep + child_env.get("PATH", "")
            child_env.pop("PYTHONHOME", None)
            if command[0] in ("python", "python3", "python.exe"):
                command[0] = str(info.python)
        elif info.kind == "target" and choice is not None:
            # dcc.md: the install's launch recipe, with the bootstrap copied next to the environment
            command, launch_env = choice.launch(info, [Path(a) for a in argv], background=background)
            child_env.update(launch_env)
            if entry is not None:
                child_env["TGZR_DCC_ENTRY"] = entry
        elif info.kind == "target":
            # A bare embedded interpreter given by path (no launcher): PYTHONPATH.
            child_env["PYTHONPATH"] = os.pathsep.join(
                p for p in (str(info.env_path), child_env.get("PYTHONPATH", "")) if p
            )
            if dcc and dcc.get("executable") and command[0] in ("dcc", "python"):
                command[0] = str(dcc["executable"])
        run_id = secrets.token_hex(8)
        record = ProcessRecord(
            id=run_id,
            org=org.rstrip("/"),
            entity_id=entity_id,
            profile=profile,
            lock_hash=info.lock_hash,
            argv=command,
            background=background,
            entry=entry,
            run_dir=self.runs_dir / run_id,
        )
        record.run_dir.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
        record.secret = self.secrets.add(
            Principal("process", name=record.id, attrs={"org": record.org, "lock_hash": info.lock_hash})
        )
        child_env.update(
            {
                "TGZR_ORG": record.org,
                "TGZR_HOME": str(self.home),  # this computer's app data (V3-D63: storages)
                "TGZR_CONTEXT": entity_id,
                "TGZR_PROFILE": profile,
                "TGZR_LOCK_HASH": info.lock_hash,
                "TGZR_AGENT_URL": self.url,
                "TGZR_AGENT_SECRET": record.secret,
                "TGZR_RUN_RESULT": str(record.result_path),
                "TGZR_RUN_STATUS": str(record.status_path),
                "traceparent": traceparent(),
            }
        )
        record.save()
        with self._lock:
            self._processes[record.id] = record
        return RunPlan(record=record, argv=command, env=child_env, cwd=cwd, env_info=info, note=note)

    def attach(self, record_id: str, pid: int | None = None, exit_code: int | None = None) -> ProcessRecord:
        """The caller spawned the run (``pid``), or it ended (``exit_code``)."""
        with self._lock:
            record = self._processes[record_id]
            if pid is not None:
                record.pid = pid
            if exit_code is not None:
                record.end(exit_code)
        record.save()
        return record

    def spawn(self, plan: RunPlan) -> ProcessRecord:
        """Start the run with its output in ``output.log`` (a file, not a pipe: the
        process survives an agent restart), and record its end when it comes."""
        record = plan.record
        output = record.output_path
        log = open(output, "ab") if output is not None else None  # noqa: SIM115 - handed to the child
        try:
            popen = subprocess.Popen(
                plan.argv,
                env=plan.env,
                cwd=plan.cwd,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT if log is not None else None,
                **_own_group(),
            )
        finally:
            if log is not None:
                log.close()
        record.popen = popen
        record.pid = popen.pid
        record.group = True
        record.save()
        threading.Thread(target=self._wait_end, args=(record,), daemon=True, name=f"run-{record.id}").start()
        return record

    def _wait_end(self, record: ProcessRecord) -> None:
        if record.popen is None:
            return
        record.popen.wait()
        if record.refresh_end():
            record.save()

    def run(self, org: str, entity_id: str, profile: str, argv: Sequence[str], **kw: Any) -> tuple[ProcessRecord, str]:
        """``POST /run``: prepare and spawn. Returns the record and the offline note."""
        plan = self.prepare_run(org, entity_id, profile, argv, **kw)
        return self.spawn(plan), plan.note

    @property
    def runs_dir(self) -> Path:
        return self.home / "agent" / "runs"

    def process(self, record_id: str) -> ProcessRecord:
        """A run, tracked or ended (its record in the runs folder survives agent
        restarts); raises ``KeyError`` for an unknown id."""
        with self._lock:
            record = self._processes.get(record_id)
        if record is None:
            if not RUN_ID_RE.match(record_id):  # a folder name: never a path
                raise KeyError(record_id)
            record = ProcessRecord.load(self.runs_dir / record_id)
            if record is None:
                raise KeyError(record_id)
            if record.ended_at is None and record.pid is not None and not pid_alive(record.pid):
                record.ended_at = _now()  # ended while no agent watched it, without a status
                record.save()
            return record
        if record.refresh_end():
            record.save()
        return record

    # -- generic runs (V3-D61) ----------------------------------------------------------

    def spawn_command(
        self,
        org: str,
        entity_id: str,
        argv: Sequence[str],
        *,
        env_ops: Sequence[Mapping[str, Any]] = (),
        cwd: str | None = None,
        label: Mapping[str, str] | None = None,
        background: bool = False,
        entry: str | None = None,
    ) -> ProcessRecord:
        """``POST /spawn``: run ``argv`` as given, in an entity's context, without an
        environment of the org (Native Apps decided everything, V3-D61). The run gets the
        agent's environment without its Python variables, then ``env_ops``
        (``tgzr.orgs.contract.cascading.EnvVarOps``), then the context variables, a
        process secret (tokens for ``org`` only) and ``TGZR_RUN_RESULT`` (where the run may
        write its result, ``result.json``); its output goes to ``output.log``. ``entry``
        (``package.module:function``) is recorded only: the caller made the command run it."""
        from tgzr.orgs.contract.cascading import EnvVarOps

        command = [str(a) for a in argv]
        if not command:
            raise ValueError("nothing to run: argv is empty")
        if entry is not None and not ENTRY_RE.match(entry):
            raise ValueError(f"entry {entry!r}: expected 'package.module:function'")
        ops = EnvVarOps.model_validate(list(env_ops))
        base = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")}
        child_env = ops.apply(base)
        run_id = secrets.token_hex(8)
        record = ProcessRecord(
            id=run_id,
            org=org.rstrip("/"),
            entity_id=entity_id,
            profile="",
            lock_hash="",
            argv=command,
            background=background,
            entry=entry,
            run_dir=self.runs_dir / run_id,
            label={str(k): str(v) for k, v in (label or {}).items()},
        )
        record.run_dir.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
        record.secret = self.secrets.add(Principal("process", name=record.id, attrs={"org": record.org}))
        child_env.update(
            {
                "TGZR_ORG": record.org,
                "TGZR_HOME": str(self.home),  # this computer's app data (V3-D63: storages)
                "TGZR_CONTEXT": entity_id,
                "TGZR_AGENT_URL": self.url,
                "TGZR_AGENT_SECRET": record.secret,
                "TGZR_RUN_ID": record.id,
                "TGZR_RUN_RESULT": str(record.result_path),
                "traceparent": traceparent(),
            }
        )
        record.save()
        with self._lock:
            self._processes[record.id] = record
        try:
            return self.spawn(RunPlan(record=record, argv=command, env=child_env, cwd=cwd, env_info=None))
        except OSError as e:
            with self._lock:
                self._processes.pop(record.id, None)
            self.secrets.revoke(record.secret)
            record.end(-1)
            record.save()
            raise ValueError(f"cannot start {command[0]}: {e}") from e

    def runs(self, org: str | None = None, *, limit: int = 100) -> list[ProcessRecord]:
        """The runs, alive and ended (their folders), newest first; only ``org``'s when given."""
        self.processes()  # records the end of runs that ended
        out: list[ProcessRecord] = []
        if self.runs_dir.is_dir():
            for folder in self.runs_dir.iterdir():
                if not RUN_ID_RE.match(folder.name):
                    continue
                try:
                    record = self.process(folder.name)
                except KeyError:
                    continue
                if org is None or record.org == org.rstrip("/"):
                    out.append(record)
        out.sort(key=lambda r: r.started_at, reverse=True)
        return out[:limit]

    def terminate(self, record_id: str, *, grace: float = TERMINATE_GRACE) -> ProcessRecord:
        """End a run: ask it (and its process group) to stop, then kill what is left after
        ``grace`` seconds. A run that already ended is returned as is."""
        record = self.process(record_id)
        if record.pid is None or not record.alive():
            return record
        _terminate_tree(record.pid, group=record.group, force=False)
        deadline = time.monotonic() + grace
        while record.alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        if record.alive():
            _terminate_tree(record.pid, group=record.group, force=True)
            if record.popen is not None:
                try:
                    record.popen.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        record.terminated = True
        if not record.refresh_end() and record.ended_at is None and not record.alive():
            record.ended_at = _now()
        record.save()
        return record

    def output(self, record_id: str, start: int = 0, size: int = OUTPUT_CHUNK) -> tuple[bytes, int, int]:
        """A run's output from byte ``start``: (bytes, next offset, total size)."""
        record = self.process(record_id)
        path = record.output_path
        if path is None or not path.is_file():
            return b"", start, 0
        total = path.stat().st_size
        start = max(0, min(start, total))
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(max(0, min(size, OUTPUT_CHUNK)))
        return data, start + len(data), total

    def wait_all(self, timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        for record in self.processes():
            if record.popen is not None:
                record.popen.wait(max(0.1, deadline - time.monotonic()))
