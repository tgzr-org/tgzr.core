"""Managed org clients (desktop.md "Managed org clients", V3-D21, V3-D22, V3-D35).

The agent starts, keeps warm and stops one ``tgzr.edge.nice_client`` process
per org, from the org's UI environment (``ui_envs`` chain, lock-hash
environments of the store). The process interface is in
``CLIENT_PROTOCOL.md`` next to this package's ``pyproject.toml``.

* **Start:** refresh the org's UI lock (``edge_requirements``, plus the
  user's packages overlay), spawn the client with its per-process secrets,
  wait for its ready signal (``POST /clients/ready``), fall back once to the
  previous UI environment when it fails (:meth:`UiEnvironments.start`).
* **Warm clients:** hidden clients beyond ``warm_clients``, idle longer than
  ``idle_minutes``, or over ``warm_memory_mb`` in total (least recently used
  first) are stopped. A shown client never.
* **Badges:** one light SSE subscription per signed-in org; on wake-ups
  (debounced) the optional ``org.attention`` query. A running client can set
  its badge itself (Host ``set_badge``).
* **Desktop events:** :class:`EventHub` feeds ``GET /clients/events``; Host
  requests from clients reach the desktop through it (:class:`HostRequests`).
* **The agent's exit:** :meth:`ClientManager.close` stops every client at the same
  time (clean stops, or kills with ``force``), each client in its own process group;
  ``closing`` events tell the desktop what is still stopping.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import secrets as _secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
from tgzr.edge.home_manager import org_slug
from tgzr.edge.home_manager.home import read_json, write_json
from tgzr.libs.localserver import LINK_PATH, Principal

from .broker import NotSignedIn
from .org_api import OrgRefused, OrgUnreachable
from .store import BuildRequest, Progress
from .ui_envs import ClientStartFailed

if TYPE_CHECKING:
    from .agent import Agent

__all__ = [
    "CLIENT_DIST",
    "CLIENT_START_TIMEOUT",
    "ClientManager",
    "ClientSettings",
    "EventHub",
    "HostRequests",
    "ManagedClient",
    "NoDesktop",
    "dev_python",
    "lock_pins",
    "process_memory_mb",
]

CLIENT_DIST = "tgzr.edge.nice_client"
CLIENT_START_TIMEOUT = 90.0
STOP_GRACE = 5.0
log = logging.getLogger("tgzr.edge.agent.clients")

HOST_OPS = ("notify", "set_badge", "open", "pick_files", "pick_folder", "reveal", "set_title")
APPROVE_OP = "approve_indexes"  # asked by the agent itself (ask_approval), never by a client
HOST_WAITING_OPS = ("pick_files", "pick_folder", APPROVE_OP)
HOST_TIMEOUT = 600.0


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _norm(org: str) -> str:
    return org.strip().rstrip("/")


def client_version() -> str:
    try:
        return metadata.version(CLIENT_DIST)
    except metadata.PackageNotFoundError:
        from ._version import __version__

        return __version__


# -- memory -----------------------------------------------------------------------


def process_memory_mb(pid: int) -> float | None:
    """The resident memory (working set) of ``pid`` in MB, or None when unknown."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [  # noqa: RUF012 - ctypes layout
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
        if not handle:
            return None
        try:
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            return counters.WorkingSetSize / 1024**2
        finally:
            kernel32.CloseHandle(handle)
    status = Path(f"/proc/{pid}/status")
    try:
        for line in status.read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


# -- settings ---------------------------------------------------------------------


@dataclass
class ClientSettings:
    """V3-D35's budget, set in the desktop's Manage view (``<home>/agent/desktop.json``)."""

    warm_clients: int = 3
    idle_minutes: float = 20
    warm_memory_mb: float = 1024

    def to_json(self) -> dict[str, Any]:
        return {
            "warm_clients": self.warm_clients,
            "idle_minutes": self.idle_minutes,
            "warm_memory_mb": self.warm_memory_mb,
        }

    @classmethod
    def from_json(cls, data: Any, base: ClientSettings | None = None) -> ClientSettings:
        base = base or cls()
        if not isinstance(data, dict):
            return base
        out = ClientSettings(**base.to_json())
        for key, kind in (("warm_clients", int), ("idle_minutes", float), ("warm_memory_mb", float)):
            if data.get(key) is not None:
                try:
                    value = kind(data[key])
                except (TypeError, ValueError):
                    raise ValueError(f"{key} must be a number") from None
                if value < 0:
                    raise ValueError(f"{key} must be 0 or more")
                setattr(out, key, value)
        return out


# -- events to the desktop --------------------------------------------------------


class EventHub:
    """Thread-safe fan-out of ``(event, payload)`` to the desktop's SSE streams."""

    def __init__(self) -> None:
        self._subs: list[queue.Queue[tuple[str, Any]]] = []
        self._lock = threading.Lock()

    def subscribe(self) -> queue.Queue[tuple[str, Any]]:
        q: queue.Queue[tuple[str, Any]] = queue.Queue()
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, Any]]) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    @property
    def listeners(self) -> int:
        with self._lock:
            return len(self._subs)

    def publish(self, event: str, payload: Any) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            q.put((event, payload))


class NoDesktop(Exception):
    """A Host request while no desktop window listens."""


class HostRequests:
    """Host service calls from clients, answered by the desktop (CLIENT_PROTOCOL.md 5)."""

    def __init__(self, hub: EventHub) -> None:
        self.hub = hub
        self._waiting: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def request(self, org: str, op: str, args: dict[str, Any], timeout: float = HOST_TIMEOUT) -> Any:
        if not self.hub.listeners:
            raise NoDesktop("no desktop window is attached")
        rid = _secrets.token_hex(8)
        done, box = threading.Event(), {}
        if op in HOST_WAITING_OPS:
            with self._lock:
                self._waiting[rid] = (done, box)
        self.hub.publish("host", {"id": rid, "org": org, "op": op, "args": args})
        if op not in HOST_WAITING_OPS:
            return None
        try:
            if not done.wait(timeout):
                raise TimeoutError(f"the desktop did not answer {op} in {timeout:.0f}s")
        finally:
            with self._lock:
                self._waiting.pop(rid, None)
        if box.get("error"):
            raise RuntimeError(str(box["error"]))
        return box.get("result")

    def reply(self, rid: str, result: Any = None, error: str | None = None) -> bool:
        with self._lock:
            entry = self._waiting.get(rid)
        if entry is None:
            return False
        done, box = entry
        box.update(result=result, error=error)
        done.set()
        return True


# -- UI locks ---------------------------------------------------------------------

_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==([^\s;\\]+)")


def lock_pins(lock_text: str) -> list[str]:
    """``name==version`` of every entry of a lock (comments and hashes left out)."""
    out: list[str] = []
    for line in lock_text.replace("\r\n", "\n").split("\n"):
        m = _PIN.match(line.strip())
        if m:
            out.append(f"{m.group(1)}=={m.group(3)}")
    return out


def dev_python(repo: str | os.PathLike[str]) -> Path:
    """``--dev-repo``: the repository's workspace interpreter (``uv sync --all-packages``
    installs every package editable there), used as the UI environment."""
    root = Path(repo).expanduser().resolve()
    python = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file():
        raise ClientStartFailed(f"{root} has no .venv: run 'uv sync --all-packages' there first")
    return python


Resolver = Callable[..., Any]


def _default_resolver(requirements: Sequence[str], target: Any, **kw: Any) -> Any:
    from tgzr.libs.package_management import compile_lock

    return compile_lock(requirements, target, **kw)


# -- the clients ------------------------------------------------------------------


@dataclass
class ManagedClient:
    org: str
    name: str = ""
    state: str = "stopped"  # stopped | starting | running | crashed | failed
    pid: int | None = None
    port: int | None = None
    lock_hash: str = ""
    fell_back: bool = False
    message: str = ""
    shown: bool = False
    last_used: float = 0.0
    last_used_at: str = ""
    host_badge: int | None = None
    attention: int | None = None
    memory_mb: float | None = None
    options: dict[str, Any] = field(default_factory=dict[str, Any])
    popen: Any = field(default=None, repr=False)
    secret: str = field(default="", repr=False)
    link_secret: str = field(default="", repr=False)
    stopping: bool = False
    ready: threading.Event = field(default_factory=threading.Event, repr=False)
    failed_error: str | None = None
    person: str = ""  # who was signed in when it started: it is this person's client, nobody else's
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}" if self.port else ""

    @property
    def badge(self) -> int | None:
        if self.state == "running" and self.host_badge is not None:
            return self.host_badge
        return self.attention

    def alive(self) -> bool:
        return self.popen is not None and self.popen.poll() is None

    def row(self) -> dict[str, Any]:
        return {
            "org": self.org,
            "name": self.name or self.org,
            "state": self.state,
            "pid": self.pid,
            "port": self.port,
            "origin": self.origin,
            "lock_hash": self.lock_hash,
            "fell_back": self.fell_back,
            "message": self.message,
            "badge": self.badge,
            "shown": self.shown,
            "reload": bool(self.options.get("reload")),
            "memory_mb": None if self.memory_mb is None else round(self.memory_mb, 1),
            "last_used_at": self.last_used_at,
        }


class ClientManager:
    def __init__(
        self,
        agent: Agent,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        memory: Callable[[int], float | None] = process_memory_mb,
        clock: Callable[[], float] = time.monotonic,
        start_timeout: float = CLIENT_START_TIMEOUT,
        resolver: Resolver = _default_resolver,
        http: httpx.Client | None = None,
        client_alone_indexes: Sequence[str] | None = None,
    ) -> None:
        self.agent = agent
        self.popen = popen
        self.memory = memory
        self.clock = clock
        self.start_timeout = start_timeout
        self.resolver = resolver
        self.http = http or httpx.Client(timeout=10)
        idx = os.environ.get("TGZR_INDEX_URL", "")
        self.org_indexes: dict[str, list[str]] = {}  # from each org's edge_requirements answer
        self.client_alone_indexes = list(
            client_alone_indexes if client_alone_indexes is not None else ([idx] if idx else [])
        )
        self.hub = EventHub()
        self.host = HostRequests(self.hub)
        self._clients: dict[str, ManagedClient] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._badge_threads: dict[str, threading.Thread] = {}
        # The agent's exit (close): org -> "stopping" | "stopped", None before it starts.
        self._closing: dict[str, str] | None = None
        self._close_forced = False
        self._closed = threading.Event()
        self._restarting: set[str] = set()  # the orgs a restart in the background was asked for

    # -- settings & files ---------------------------------------------------------

    @property
    def settings_file(self) -> Path:
        return self.agent.agent_dir / "desktop.json"

    @property
    def settings(self) -> ClientSettings:
        try:
            data = read_json(self.settings_file)
        except ValueError:
            data = None
        return ClientSettings.from_json(data)

    def set_settings(self, data: dict[str, Any]) -> ClientSettings:
        new = ClientSettings.from_json(data, self.settings)
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.settings_file, new.to_json())
        self.enforce_budget()
        return new

    def _packages_file(self, org: str) -> Path:
        return self.agent.agent_dir / "ui" / f"{org_slug(org)}.packages.json"

    def user_packages(self, org: str) -> list[str]:
        """The user's own packages for this org (D61, V3-D22 overlay)."""
        try:
            data: Any = read_json(self._packages_file(org))
        except ValueError:
            return []
        reqs = data.get("requirements") if isinstance(data, dict) else None
        return [str(r) for r in reqs] if isinstance(reqs, list) else []

    def set_user_packages(self, org: str, requirements: Sequence[str]) -> None:
        self._packages_file(org).parent.mkdir(parents=True, exist_ok=True)
        write_json(self._packages_file(org), {"org": _norm(org), "requirements": list(requirements)})

    def set_overlay(self, org: str, packages: Sequence[str], progress: Progress = lambda _m: None) -> str:
        """``POST /clients/overlay``: save the user's packages and resolve
        ``org lock + packages`` (constrained by the org's pins). The new
        environment is built in the background and offered (``pending``);
        an empty list goes back to the org's lock. Returns the lock hash."""
        self.set_user_packages(org, packages)
        notes: list[str] = []

        def note(message: str) -> None:
            notes.append(message)
            progress(message)

        self.agent.publisher_policy.invalidate()  # the managing org may accept more since
        lock_hash = self.refresh_ui_lock(org, note, again=True)
        if lock_hash is None:
            raise ValueError("; ".join(notes) or f"{org} gave no UI lock")
        if packages and any("your own packages" in n and "left out" in n for n in notes):
            raise ValueError(notes[-1])
        self._changed()
        return lock_hash

    def restart(self, org: str, progress: Progress = lambda _m: None) -> ManagedClient:
        """Stop and start again with the same options; a pending UI environment is accepted first."""
        c = self.client(org)
        options, shown = dict(c.options), c.shown
        self.agent.ui.accept_pending(c.org)
        self.stop(org, "restarting")
        c = self.start(
            org,
            window=str(options.get("window") or "none"),
            reload=bool(options.get("reload")),
            dev_repo=options.get("dev_repo") or None,
            desktop=bool(options.get("desktop", True)),
            progress=progress,
        )
        c.shown = shown
        self._changed()
        return c

    def restart_in_background(self, org: str) -> threading.Thread:
        """For ``POST /clients/restart``: the caller may be the client being restarted. Asked
        again before the client stopped (by itself and by :meth:`signed_in`): once."""
        key = _norm(org)
        with self._lock:
            asked = key in self._restarting
            self._restarting.add(key)

        def work() -> None:
            if asked:
                return
            try:
                time.sleep(0.2)  # let the answer reach the caller first
                self.restart(org)
            except Exception as e:  # noqa: BLE001 - the row carries the reason
                c = self.client(org)
                c.state, c.message = "failed", str(e)
                self._changed()
            finally:
                with self._lock:
                    self._restarting.discard(key)
            self.signed_in(org)  # somebody else may have signed in while it started

        thread = threading.Thread(target=work, name=f"client-restart-{org_slug(org)}", daemon=True)
        thread.start()
        return thread

    def signed_in(self, org: str) -> None:
        """After a sign-in: a client started for somebody else (or for nobody) starts again. What
        its apps read and kept is the other person's, in more places than anybody can clear."""
        with self._lock:
            c = self._clients.get(_norm(org))
        if c is None or not c.alive() or c.person == (self.agent.broker.person(org) or ""):
            return
        c.attention = None
        self.restart_in_background(org)

    def log_file(self, org: str) -> Path:
        return self.agent.agent_dir / "logs" / f"client-{org_slug(org)}.log"

    # -- rows -----------------------------------------------------------------------

    def client(self, org: str) -> ManagedClient:
        org = _norm(org)
        with self._lock:
            c = self._clients.get(org)
            if c is None:
                c = self._clients[org] = ManagedClient(org=org, name=self._org_name(org))
            return c

    def _org_name(self, org: str) -> str:
        try:
            from tgzr.edge.home_manager import Home

            return Home.open(self.agent.home).org(org).name
        except Exception:  # noqa: BLE001 - not a home yet, or an org not recorded
            return org

    def known_orgs(self) -> list[str]:
        orgs: list[str] = []
        try:
            from tgzr.edge.home_manager import Home

            orgs = [o.url for o in Home.open(self.agent.home).orgs()]
        except Exception:  # noqa: BLE001
            pass
        with self._lock:
            orgs += [o for o in self._clients if o not in orgs]
        return orgs

    def rows(self) -> list[dict[str, Any]]:
        """Every known org's client; ``pending``: a UI environment built and
        waiting for a restart (an update, the user's packages, a new executable)."""
        rows = []
        client = f"{CLIENT_DIST}=={client_version()}"
        for o in self.known_orgs():
            chain = self.agent.ui.chain(o)
            # ``ui_failed``: the UI environment wanted now could not be built (lock hash -> why). What
            # failed for a list of packages or an org's lock since replaced says nothing any more.
            old = {chain.current, chain.pending}
            wanted = [h for h in chain.build_errors if h not in old and chain.target in (None, h)]
            failed = {h: chain.build_errors[h] for h in wanted}
            # ``ui_approvals``: the indexes the user may approve to have it (lock hash -> name, url).
            approvals = {h: r["indexes"] for h, r in chain.refused.items() if h in wanted and r["approvable"]}
            rows.append(
                {
                    **self.client(o).row(),
                    "pending": chain.pending,
                    "ui_failed": failed,
                    "ui_approvals": approvals,
                    # The client this agent installs: the running one can be older (an update waits).
                    "ui_client": client,
                    # The org's UI lock the agent last used, and the environment it means here
                    # (with the user's own packages): what the client compares against.
                    "ui_org_lock": chain.org_lock,
                    "ui_target": chain.target,
                }
            )
        return rows

    def _changed(self) -> None:
        if self.hub.listeners:
            self.hub.publish("clients", {"clients": self.rows()})

    # -- UI environments ------------------------------------------------------------

    def _target(self) -> Any:
        from tgzr.libs.package_management import Target

        from .agent import host_target

        return Target(f"{sys.version_info.major}.{sys.version_info.minor}", host_target()["python_platform"])

    def _request(self, org: str, lock_hash: str, lock_text: str) -> BuildRequest:
        target = self._target()
        return BuildRequest(
            lock_hash=lock_hash,
            lock_text=lock_text,
            interpreter=target.python_version,
            org=org,
            target={"python_version": target.python_version, "python_platform": target.python_platform},
            what="the client",
        )

    def overlay(self, lock_text: str, user: Sequence[str], indexes: Sequence[str]) -> tuple[str, str]:
        """``org lock + user packages``, constrained by the org lock (V3-D22),
        resolved against ``indexes`` (the org's, in priority order)."""
        if not indexes:
            raise ValueError("no package index to install them from: the org gave none (set TGZR_INDEX_URL to use one)")
        pins = lock_pins(lock_text)
        lock = self.resolver([*pins, *user], self._target(), constraints=pins, indexes=list(indexes))
        return lock.lock_hash, lock.text

    def edge_params(self) -> dict[str, str]:
        """The ``edge_requirements`` query's parameters for this desktop."""
        target = self._target()
        return {
            "client": f"{CLIENT_DIST}=={client_version()}",
            "python_version": target.python_version,
            "python_platform": target.python_platform,
        }

    def policy_changed(self) -> threading.Thread | None:
        """The home's publisher policy changed (its managing org, an approval): forget what it
        refused before, and try those orgs' UI environments again in the background."""
        refused = [org for org in self.known_orgs() if self.agent.ui.forget_refusals(org)]
        if not refused:
            return None
        self._changed()

        def work() -> None:
            for org in refused:
                try:
                    self.refresh_ui_lock(org)
                except Exception as e:  # noqa: BLE001 - tried again at the client's next start
                    log.warning("the UI environment of %s could not be tried again: %s", org, e)

        thread = threading.Thread(target=work, name="ui-policy-changed", daemon=True)
        thread.start()
        return thread

    def ask_approval(self, org: str) -> dict[str, Any]:
        """An org's client asks for the indexes its update needs (``POST /policy/ask-approval``).
        The user answers in the desktop's own dialog: a client runs the org's packages, which
        must not approve an index by themselves. The indexes are the ones the agent recorded,
        never the client's. Returns ``approved`` and the ``lock_hash`` now being built."""
        org = _norm(org)
        chain = self.agent.ui.chain(org)
        refused = chain.refused.get(chain.target or "") or {}
        if not refused.get("approvable"):
            raise ValueError(f"the client of {org} waits for no approval on this computer")
        indexes = refused["indexes"]
        if self.host.request(org, APPROVE_OP, {"indexes": indexes}) is not True:
            return {"approved": False, "lock_hash": None}
        for index in indexes:
            self.agent.publisher_policy.approve(index["url"])
        self.agent.ui.forget_refusals(org)
        lock_hash = self.refresh_ui_lock(org)
        self.policy_changed()  # the other orgs that waited for the same indexes
        self._changed()
        return {"approved": True, "lock_hash": lock_hash}

    def refresh_ui_lock(
        self, org: str, progress: Progress = lambda _m: None, *, required: bool = False, again: bool = False
    ) -> str | None:
        """Ask the org for its UI lock and apply it to the chain: made current
        when there is none yet, else built in the background and offered
        (``pending``). Returns the org's (or overlay's) hash, None when the
        org cannot answer (not signed in, offline, conflict). ``required``: there is no
        environment to fall back on, so not signed in, unreachable and refused are raised.
        ``again``: the user asked for it, so what failed before is tried again now."""
        org = _norm(org)
        try:
            answer = self.agent.org_api.edge_requirements(org, self.edge_params())
        except NotSignedIn:
            if required:
                raise
            progress(f"not signed in to {org}: using the last UI environment")
            return None
        except OrgUnreachable as e:
            if required:
                raise
            progress(f"{e}: using the last UI environment")
            return None
        except OrgRefused as e:
            if required:
                raise
            progress(f"{org} gave no UI lock: {e}")
            return None
        self.agent.connections.remember(org, answer)
        # The indexes the org builds from: the client alone comes from them when it gives no lock.
        self.org_indexes[org] = [str(i) for i in answer.get("indexes") or [] if isinstance(i, str) and i]
        lock_hash, lock_text = answer.get("lock_hash"), answer.get("lock_text")
        org_lock = lock_hash
        if not lock_hash or not lock_text:
            conflicts = "; ".join(
                str(c.get("message", "")) for c in answer.get("conflicts") or [] if isinstance(c, dict)
            )
            progress(f"the org's UI requirements do not resolve: {conflicts or 'no lock'}")
            return None
        user = self.user_packages(org)
        if user:
            try:
                indexes = self.org_indexes[org] or self.client_alone_indexes
                lock_hash, lock_text = self.overlay(lock_text, user, indexes)
            except ValueError as e:  # nothing to resolve against: not a conflict
                progress(f"your own packages are left out: {e}")
            except Exception as e:  # noqa: BLE001 - the user's packages must not block the client
                progress(f"your own packages do not resolve with the org's lock, left out: {e}")
        self.agent.ui.set_target(org, str(org_lock), str(lock_hash))
        if again:
            self.agent.ui.forget_failure(org, str(lock_hash))
        chain = self.agent.ui.chain(org)
        req = self._request(org, str(lock_hash), str(lock_text))
        if chain.current is None:
            progress(f"building the UI environment {str(lock_hash)[:12]}")
            self.agent.ui.set_current(org, req, progress)
        elif lock_hash not in (chain.current, chain.pending) and lock_hash not in chain.failing:
            progress(f"a new UI environment {str(lock_hash)[:12]} is built in the background")
            self.agent.ui.prefetch_in_background(org, req, on_done=lambda _i, _e: self._changed())
        return str(lock_hash)

    def ensure_client_alone(self, org: str, progress: Progress = lambda _m: None) -> None:
        """When the org's UI requirements do not resolve: a UI environment with the client alone."""
        if self.agent.ui.chain(org).current:
            return
        indexes = self.client_alone_indexes or self.org_indexes.get(_norm(org), [])
        if not indexes:
            raise ClientStartFailed(
                f"{org} has no UI environment on this computer yet, and the org gave neither its UI lock "
                "nor a package index: ask an org admin to check its modules' UI requirements"
            )
        progress("building the client alone (the org's UI requirements do not resolve)")
        try:
            lock = self.resolver([f"{CLIENT_DIST}=={client_version()}"], self._target(), indexes=indexes)
        except Exception as e:  # noqa: BLE001
            raise ClientStartFailed(f"the client cannot be installed: {e}") from e
        self.agent.ui.set_current(org, self._request(org, lock.lock_hash, lock.text), progress)

    # -- starting -------------------------------------------------------------------

    def start(
        self,
        org: str,
        *,
        window: str = "none",
        reload: bool = False,
        dev_repo: str | None = None,
        desktop: bool = True,
        progress: Progress = lambda _m: None,
    ) -> ManagedClient:
        """Start the org's client (or return the running one: single instance)."""
        c = self.client(org)
        with c.lock:
            if c.state == "running" and c.alive():
                self._touch(c)
                return c
            c.state, c.message, c.fell_back, c.stopping = "starting", "", False, False
            c.options = {"window": window, "reload": reload, "dev_repo": dev_repo, "desktop": desktop}
            self._changed()
            try:
                if dev_repo:
                    self._spawn_and_wait(c, dev_python(dev_repo), "dev")
                    fell_back = False
                else:
                    # Without an environment yet, the org's answer is needed: the caller signs the
                    # user in, or says why the org refused.
                    required = self.agent.ui.chain(c.org).current is None
                    if self.refresh_ui_lock(c.org, progress, required=required) is None:
                        self.ensure_client_alone(c.org, progress)
                    _, fell_back = self.agent.ui.start(
                        c.org, lambda info: self._spawn_and_wait(c, info.python, info.lock_hash)
                    )
                c.fell_back = fell_back
                if fell_back:
                    c.message = "the new UI environment failed to start: back on the previous one"
                    progress(c.message)
                c.state = "running"
                self._touch(c)
            except Exception as e:
                c.state, c.message = "failed", str(e)
                raise
            finally:
                self._changed()
        return c

    def _spawn_and_wait(self, c: ManagedClient, python: Path, lock_hash: str) -> None:
        if c.secret:
            self.agent.secrets.revoke(c.secret)
        c.person = self.agent.broker.person(c.org) or ""
        c.secret = self.agent.secrets.add(
            Principal(
                "process",
                name=f"client:{org_slug(c.org)}",
                attrs={"org": c.org, "client": "1", "lock_hash": lock_hash, "person": c.person},
            )
        )
        c.link_secret = _secrets.token_urlsafe(32)
        c.lock_hash, c.port, c.pid, c.failed_error = lock_hash, None, None, None
        c.ready.clear()
        window = str(c.options.get("window") or "none")
        argv = [str(python), "-m", CLIENT_DIST, "--window", window]
        if c.options.get("reload"):
            argv.append("--reload")
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        env.pop("VIRTUAL_ENV", None)
        env.update(
            {
                "TGZR_ORG": c.org,
                "TGZR_HOME": str(self.agent.home),
                "TGZR_AGENT_URL": self.agent.url,
                "TGZR_AGENT_SECRET": c.secret,
                "TGZR_CLIENT_LINK_SECRET": c.link_secret,
                "TGZR_LOCK_HASH": lock_hash,
                "TGZR_CLIENT_WINDOW": window,
            }
        )
        if c.options.get("dev_repo"):
            env["TGZR_DEV_REPO"] = str(c.options["dev_repo"])  # shown in Manage > Overview
        else:
            env.pop("TGZR_DEV_REPO", None)
        if c.options.get("desktop", True) and window == "none":
            env["TGZR_DESKTOP"] = "1"
        else:
            env.pop("TGZR_DESKTOP", None)
        log = self.log_file(c.org)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as out:
            out.write(f"\n--- {_now()} starting {lock_hash[:12]}: {' '.join(argv)}\n".encode())
            out.flush()
            from .agent import _own_group

            # Its own process group: a Ctrl-C in the terminal of `tgzr --headless` reaches the
            # agent only, which decides how its clients stop; a forced stop kills the group.
            c.popen = self.popen(
                argv,
                env=env,
                cwd=str(self.agent.home),
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                **_own_group(),
            )
        c.pid = getattr(c.popen, "pid", None)
        deadline = self.clock() + self.start_timeout
        while True:
            if c.ready.wait(0.05):
                if c.failed_error is None:
                    return
                self._kill(c)
                self._fail(c, f"the client failed to start: {c.failed_error}")
            code = c.popen.poll()
            if code is not None:
                self._fail(c, f"the client exited (code {code}) before it was ready{self._tail(c.org)}")
            if self.clock() > deadline:
                self._kill(c)
                self._fail(c, f"the client was not ready within {self.start_timeout:.0f}s{self._tail(c.org)}")

    def _fail(self, c: ManagedClient, message: str) -> None:
        self.agent.secrets.revoke(c.secret)
        c.secret = ""
        raise ClientStartFailed(message)

    def _tail(self, org: str, lines: int = 8) -> str:
        try:
            text = self.log_file(org).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        tail = [line for line in text.splitlines() if line.strip()][-lines:]
        return (":\n" + "\n".join(tail)) if tail else ""

    def _find(self, principal: Principal) -> ManagedClient | None:
        org = _norm(principal.attrs.get("org", ""))
        with self._lock:
            c = self._clients.get(org)
        if c is None or principal.kind != "process" or principal.attrs.get("client") != "1":
            return None
        return c

    def ready(self, principal: Principal, port: int, pid: int | None = None) -> ManagedClient:
        """``POST /clients/ready`` from the client process."""
        c = self._find(principal)
        if c is None:
            raise PermissionError("only a managed org client may report ready")
        c.port = int(port)
        if pid:
            c.pid = int(pid)
        c.ready.set()
        return c

    def failed(self, principal: Principal, error: str) -> None:
        c = self._find(principal)
        if c is None:
            raise PermissionError("only a managed org client may report a failure")
        c.failed_error = error or "unknown error"
        c.ready.set()

    def launch_url(self, org: str) -> str:
        """A one-time launch link of the running client (its guard's link endpoint)."""
        c = self.client(org)
        if c.state != "running" or not c.port:
            raise ValueError(f"the client of {c.org} is not running")
        r = self.http.get(c.origin + LINK_PATH, headers={"Authorization": f"Bearer {c.link_secret}"})
        if r.status_code != 200:
            raise ValueError(f"the client of {c.org} gave no launch link ({r.status_code})")
        return str(r.json()["url"])

    # -- visibility, stopping, budget ------------------------------------------------

    def _touch(self, c: ManagedClient) -> None:
        c.last_used, c.last_used_at = self.clock(), _now()

    def set_shown(self, org: str, shown: bool) -> ManagedClient:
        c = self.client(org)
        c.shown = shown
        self._touch(c)  # hiding counts as a use: idle time starts now
        self._changed()
        self.enforce_budget()
        return c

    def _kill(self, c: ManagedClient) -> None:
        if c.popen is None:
            return
        try:
            c.popen.terminate()
            c.popen.wait(STOP_GRACE)
        except Exception:  # noqa: BLE001
            try:
                c.popen.kill()
            except Exception:  # noqa: BLE001, S110
                pass

    def _force_kill(self, c: ManagedClient) -> None:
        """Kill the client now, with the processes it started (its process group, e.g. the
        reloader's child): no clean stop, its apps' shutdown handlers do not run."""
        popen = c.popen
        if popen is None:
            return
        if isinstance(popen, subprocess.Popen):  # a real client leads its own process group
            from .agent import _terminate_tree

            _terminate_tree(popen.pid, group=True, force=True)
        else:
            popen.kill()
        try:
            popen.wait(STOP_GRACE)
        except Exception:  # noqa: BLE001, S110 - killed: nothing more to do
            pass

    def stop(self, org: str, reason: str = "", *, force: bool = False) -> ManagedClient:
        """Stop the org's client: a clean stop (``/_tgzr/shutdown``, then terminate, then
        kill), or with ``force`` a kill at once."""
        c = self.client(org)
        c.stopping = True
        if c.alive() and force:
            self._force_kill(c)
        if c.alive():
            if c.port and c.link_secret:
                try:
                    self.http.post(
                        c.origin + "/_tgzr/shutdown", headers={"Authorization": f"Bearer {c.link_secret}"}, timeout=2
                    )
                    c.popen.wait(STOP_GRACE)
                except Exception:  # noqa: BLE001 - not supported, or too slow: terminate
                    pass
            if c.alive():
                self._kill(c)
        if c.secret:
            self.agent.secrets.revoke(c.secret)
            c.secret = ""
        c.state, c.port, c.pid, c.memory_mb, c.host_badge = "stopped", None, None, None, None
        c.message = reason
        self._changed()
        return c

    def poll(self) -> None:
        """Notice crashes and measure memory."""
        with self._lock:
            clients = list(self._clients.values())
        changed = False
        for c in clients:
            if c.state != "running" or c.popen is None:
                continue
            code = c.popen.poll()
            if code is not None and not c.stopping:
                c.state = "crashed"
                c.message = f"the client stopped unexpectedly (exit code {code})"
                c.port = c.pid = c.memory_mb = None
                if c.secret:
                    self.agent.secrets.revoke(c.secret)
                    c.secret = ""
                changed = True
            elif c.pid:
                c.memory_mb = self.memory(c.pid)
        if changed:
            self._changed()

    def enforce_budget(self) -> list[str]:
        """Stop hidden warm clients over V3-D35's budget. Returns the stopped orgs."""
        s = self.settings
        now = self.clock()
        with self._lock:
            clients = list(self._clients.values())
        hidden = [c for c in clients if c.state == "running" and not c.shown]
        hidden.sort(key=lambda c: c.last_used, reverse=True)  # most recent first
        victims: dict[str, str] = {}
        for c in hidden[s.warm_clients :]:
            victims[c.org] = f"stopped: more than {s.warm_clients} warm clients"
        for c in hidden:
            if c.org not in victims and now - c.last_used > s.idle_minutes * 60:
                victims[c.org] = f"stopped after {s.idle_minutes:g} idle minutes"
        rest = [c for c in hidden if c.org not in victims]
        total = sum(c.memory_mb or 0 for c in rest)
        while rest and total > s.warm_memory_mb:
            c = rest.pop()  # least recently used
            total -= c.memory_mb or 0
            victims[c.org] = f"stopped: warm clients over {s.warm_memory_mb:g} MB"
        for org, reason in victims.items():
            self.stop(org, reason)
        return list(victims)

    # -- Host ---------------------------------------------------------------------

    def host_request(self, principal: Principal, op: str, args: dict[str, Any]) -> Any:
        c = self._find(principal)
        if c is None:
            raise PermissionError("only a managed org client may call the Host service")
        if op not in HOST_OPS:
            raise ValueError(f"unknown host operation {op!r}")
        if op == "set_badge":
            count = args.get("count")
            c.host_badge = None if count is None else int(count)
            self._changed()
            return None
        return self.host.request(c.org, op, args)

    # -- badges ---------------------------------------------------------------------

    def set_attention(self, org: str, count: int | None) -> None:
        c = self.client(org)
        if c.attention != count:
            c.attention = count
            self._changed()

    def _org_events(self, org: str) -> Iterator[None]:
        """Yield on each event of the org's SSE stream (``GET /events/stream``)."""
        token = self.agent.broker.access_token(org)
        with httpx.stream(
            "GET",
            org.rstrip("/") + "/events/stream",
            headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
            timeout=httpx.Timeout(10, read=None),
        ) as r:
            if r.status_code >= 400:
                raise OrgRefused(f"{org} refused the event stream ({r.status_code})", r.status_code)
            for line in r.iter_lines():
                if line.startswith("data:"):
                    yield None

    def watch_badges(
        self,
        org: str,
        *,
        events: Callable[[str], Iterator[None]] | None = None,
        debounce: float = 2.0,
        retry: float = 30.0,
    ) -> threading.Thread:
        """One light SSE subscription per signed-in org; ``org.attention`` on wake-ups."""
        org = _norm(org)
        source = events or self._org_events
        dirty = threading.Event()
        dirty.set()  # a first count at once

        def query() -> None:
            while not self._stop.is_set():
                if not dirty.wait(0.5):
                    continue
                if self._stop.wait(debounce):
                    return
                dirty.clear()
                try:
                    self.set_attention(org, self.agent.org_api.attention(org))
                except Exception:  # noqa: BLE001 - not signed in, offline: keep the last count
                    pass

        def read() -> None:
            while not self._stop.is_set():
                try:
                    for _ in source(org):
                        dirty.set()
                        if self._stop.is_set():
                            return
                except Exception:  # noqa: BLE001, S110 - reconnect below
                    pass
                if self._stop.wait(retry):
                    return
                dirty.set()

        threading.Thread(target=query, name=f"badge-q-{org_slug(org)}", daemon=True).start()
        reader = threading.Thread(target=read, name=f"badge-sse-{org_slug(org)}", daemon=True)
        reader.start()
        self._badge_threads[org] = reader
        return reader

    def start_background(self, poll_every: float = 2.0, budget_every: float = 30.0) -> None:
        """The monitor (crashes, memory, budget) and the badge watchers of signed-in orgs."""

        def monitor() -> None:
            last_budget = 0.0
            while not self._stop.wait(poll_every):
                try:
                    self.poll()
                    if self.clock() - last_budget >= budget_every:
                        last_budget = self.clock()
                        self.enforce_budget()
                    known = self.known_orgs()
                    self.agent.managing.observe(known)  # the first org added manages the home
                    for org in known:
                        if org not in self._badge_threads and self.agent.broker.signed_in(org):
                            self.watch_badges(org)
                except Exception as e:  # noqa: BLE001 - the monitor must keep running
                    print(f"tgzr agent: client monitor: {e}", file=sys.stderr)

        threading.Thread(target=monitor, name="client-monitor", daemon=True).start()

    # -- the agent's exit ---------------------------------------------------------------

    def close(self, *, force: bool = False, then: Callable[[], None] | None = None) -> None:
        """Stop every org client for the agent's exit (the desktop's Quit, a Ctrl-C), all at
        the same time, in a thread; ``then`` runs once they are all stopped (it stops the
        agent's server). ``force`` kills them instead of a clean stop. Called again while
        closing, ``force`` kills the clients still running, and ``then`` is ignored.

        The desktop follows it on ``GET /clients/events``: ``closing`` events
        (:meth:`closing_payload`), the last one with ``done``, which ends the stream."""
        with self._lock:
            started = self._closing is not None
            if not started:
                self._closing = {}
            if force:
                self._close_forced = True
        if not started:
            threading.Thread(target=self._close_all, args=(then,), name="clients-close", daemon=True).start()
        elif force:
            with self._lock:
                running = [c for c in self._clients.values() if c.alive()]
            for c in running:
                self._force_kill(c)

    def shutdown(self, *, force: bool = False) -> None:
        """:meth:`close` and wait until every client is stopped (the agent's last step)."""
        self.close(force=force)
        self._closed.wait()

    def closing_payload(self, done: bool = False) -> dict[str, Any]:
        """A ``closing`` event: each org whose client was running when the agent started to
        close (``state``: ``stopping`` or ``stopped``), ``forced`` (killed, not stopped
        cleanly) and ``done`` (every client stopped: the agent exits now)."""
        with self._lock:
            closing = dict(self._closing or {})
            forced = self._close_forced
        orgs = [{"org": o, "name": self.client(o).name or o, "state": state} for o, state in closing.items()]
        return {"orgs": orgs, "forced": forced, "done": done}

    def _publish_closing(self, done: bool = False) -> None:
        self.hub.publish("closing", self.closing_payload(done))

    def _close_all(self, then: Callable[[], None] | None) -> None:
        try:
            self._stop.set()  # the monitor and the badge watchers end
            with self._lock:
                running = [c for c in self._clients.values() if c.alive()]
                self._closing = {c.org: "stopping" for c in running}
            self._publish_closing()
            threads = [
                threading.Thread(target=self._close_one, args=(c,), name=f"close-{org_slug(c.org)}", daemon=True)
                for c in running
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self._publish_closing(done=True)
        finally:
            self._closed.set()
            if then is not None:
                then()

    def _close_one(self, c: ManagedClient) -> None:
        try:
            with self._lock:
                force = self._close_forced
            self.stop(c.org, "the agent stopped", force=force)
        except Exception as e:  # noqa: BLE001 - the other clients still stop
            print(f"tgzr agent: stopping {c.org}: {e}", file=sys.stderr)
            self._force_kill(c)
        with self._lock:
            if self._closing is not None:
                self._closing[c.org] = "stopped"
        self._publish_closing()
