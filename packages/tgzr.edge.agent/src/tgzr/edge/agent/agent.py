"""The agent's core, without HTTP: the environment store (the org clients' UI
environments, by lock hash), generic runs in an entity's context (``/spawn``,
V3-D61), tracked processes and GC (requirements-and-environments.md "The agent").

Home layout it uses::

    <home>/agent/instance.json      # port and pid only (server.py)
    <home>/agent/locks/             # token refresh locks
    <home>/agent/ui/<org>.json      # UI environment chains
    <home>/agent/managing.json      # the managing org (managed.py)
    <home>/agent/publisher_*.json   # its cached publisher policy; approvals of unmanaged homes
    <home>/agent/runs/<id>/         # one run's record, output, result and status
    <home>/envs/...                 # the store (store.py)
"""

from __future__ import annotations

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
from typing import Any, TypedDict

from tgzr.edge.home_manager import pid_alive
from tgzr.edge.home_manager.home import read_json, write_json
from tgzr.libs.localserver import Principal, Secrets
from tgzr.orgs.connect import KeyringTokenStore

from . import gc as _gc
from .broker import TokenBroker
from .clients import ClientManager
from .managed import Connections, ManagedPolicy, Managing
from .org_api import OrgApi
from .policy import PublisherPolicy
from .store import EnvStore, UvBuilder
from .ui_envs import UiEnvironments

__all__ = ["Agent", "ProcessRecord", "host_target", "traceparent"]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class _GroupArgs(TypedDict, total=False):
    creationflags: int
    start_new_session: bool


def _own_group() -> _GroupArgs:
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
    (this interpreter's)."""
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
    """A run the agent started (``POST /spawn``). Its folder (``<home>/agent/runs/<id>``)
    keeps its record (``record.json``), its captured output (``output.log``) and the
    result the run may write (``result.json``), so they survive an agent restart (V3-D52)."""

    id: str
    org: str
    entity_id: str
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
    # Who started it (TokenBroker.person): it gets this person's tokens only, and the org's client
    # shows it to this person only. Empty: nobody was signed in, or an older agent started it.
    person: str = ""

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

    def refresh_end(self) -> bool:
        """Record the end when it is known (the process this agent spawned ended);
        True when it changed."""
        if self.exit_code is not None:
            return False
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
            "person": self.person,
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
            person=str(data.get("person") or ""),
        )
        record.refresh_end()
        return record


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
        if broker is None:
            # Sign-ins belong to this home (V3-D87): the keyring entry names its folder.
            broker = TokenBroker(self.agent_dir / "locks", store=KeyringTokenStore(scope=str(home.resolve())))
        self.broker = broker
        self.org_api = org_api if org_api is not None else OrgApi(self.broker.access_token, self.broker.invalidate)
        # Which org manages this home, and its publisher policy (V3-D26, managed.py).
        self.managing = Managing(self.agent_dir, lambda: self.clients.known_orgs())
        self.publisher_policy = ManagedPolicy(self.agent_dir, self.managing, self.org_api.publisher_policy)
        if policy is None:
            policy = self.publisher_policy
        self.store = store if store is not None else EnvStore(home / "envs", builder=builder, policy=policy)
        # Service connections declared by each org's edge requirements (cross-org.md).
        self.connections = Connections(lambda org: self.org_api.edge_requirements(org, self.clients.edge_params()))
        self.broker.connected_orgs = lambda org: [c["org"] for c in self.connections.declared(org)]
        self.ui = UiEnvironments(self.agent_dir / "ui", self.store)
        self.secrets = secrets if secrets is not None else Secrets()
        self.url = url  # set by the server once it listens
        # Stops the server this agent runs in (set by ``serve``; ``POST /shutdown``).
        self.stop_server: Callable[[], None] | None = None
        self._processes: dict[str, ProcessRecord] = {}
        self._lock = threading.Lock()
        self.clients = ClientManager(self)  # managed org clients (desktop.md, M5)
        self.broker.on_signed_in = self.clients.signed_in

    def environments(self) -> list[dict[str, Any]]:
        pins, ui = self.store.pins(), self.ui.protected()
        rows: list[dict[str, Any]] = []
        for env in self.store.all():
            row = env.summary()
            row.update(pinned=env.lock_hash in pins, ui=env.lock_hash in ui)
            rows.append(row)
        return rows

    def gc(self, *, budget_gb: float | None = None, dry_run: bool = False) -> _gc.GcResult:
        result = _gc.collect(
            self.store,
            ui=self.ui.protected(),
            budget_gb=_gc.ENV_BUDGET_GB if budget_gb is None else budget_gb,
            dry_run=dry_run,
        )
        running = {p.id for p in self.processes() if p.alive()}
        result.runs_removed = _gc.collect_runs(self.runs_dir, running=running, dry_run=dry_run)
        return result

    # -- processes --------------------------------------------------------------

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

    def _spawn(self, record: ProcessRecord, env: Mapping[str, str], cwd: str | None) -> ProcessRecord:
        """Start the run with its output in ``output.log`` (a file, not a pipe: the
        process survives an agent restart), and record its end when it comes."""
        output = record.output_path
        log = open(output, "ab") if output is not None else None  # noqa: SIM115 - handed to the child
        try:
            popen = subprocess.Popen(
                record.argv,
                env=dict(env),
                cwd=cwd,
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
            argv=command,
            background=background,
            entry=entry,
            run_dir=self.runs_dir / run_id,
            label={str(k): str(v) for k, v in (label or {}).items()},
            person=self.broker.person(org) or "",
        )
        record.run_dir.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
        record.secret = self.secrets.add(
            Principal("process", name=record.id, attrs={"org": record.org, "person": record.person})
        )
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
            return self._spawn(record, child_env, cwd)
        except OSError as e:
            with self._lock:
                self._processes.pop(record.id, None)
            self.secrets.revoke(record.secret)
            record.end(-1)
            record.save()
            raise ValueError(f"cannot start {command[0]}: {e}") from e

    def runs(self, org: str | None = None, *, person: str | None = None, limit: int = 100) -> list[ProcessRecord]:
        """The runs, alive and ended (their folders), newest first; only ``org``'s, and only those
        ``person`` started, when given."""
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
                if (org is None or record.org == org.rstrip("/")) and person in (None, record.person):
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
