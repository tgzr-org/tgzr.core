"""Running the agent: one per OS user session.

* Holds ``<home>/agent/agent.lock`` while it runs (single instance).
* Listens on ``127.0.0.1`` on a random port behind the
  :class:`~tgzr.libs.localserver.LocalAccessGuard`, accepting the per-user
  secret (keyring entry ``tgzr.agent``) and the per-process secrets it gives
  to the processes it starts.
* Writes ``<home>/agent/instance.json`` with the port and pid only, once it
  listens, and removes it when it stops.
* Runs GC daily.
* Stops: ``POST /shutdown`` (the desktop's Quit) stops every org client, then the
  server; a SIGTERM too, and a SIGINT (Ctrl-C in the terminal of ``tgzr --headless``)
  kills the org clients instead (runs are left alone). The lock is released last.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import httpx
from filelock import FileLock, Timeout
from tgzr.edge.home_manager import pid_alive
from tgzr.edge.home_manager.home import read_json, write_json
from tgzr.libs.localserver import LocalAccessGuard, Principal, Secrets, local_hosts, user_secret

from .agent import Agent
from .api import create_app

__all__ = ["AlreadyRunning", "Instance", "ensure_running", "instance", "serve"]

GC_INTERVAL = 24 * 3600.0


class AlreadyRunning(Exception):
    pass


class Instance:
    def __init__(self, port: int, pid: int) -> None:
        self.port = port
        self.pid = pid

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def instance_file(home: Path) -> Path:
    return home / "agent" / "instance.json"


def instance(home: Path) -> Instance | None:
    """The running agent of this home, if its process is alive."""
    try:
        data: Any = read_json(instance_file(home))
    except ValueError:
        return None
    if not isinstance(data, dict) or "port" not in data or "pid" not in data:
        return None
    if not pid_alive(int(data["pid"])):
        return None
    return Instance(int(data["port"]), int(data["pid"]))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_server(home: Path, agent: Agent | None = None, port: int = 0, secret: str | None = None) -> tuple[Any, Agent]:
    """The uvicorn server and its agent (not started)."""
    import uvicorn

    port = port or _free_port()
    secrets = agent.secrets if agent is not None else Secrets()
    secrets.add(Principal("user", name="tgzr"), secret or user_secret() or "")
    agent = agent or Agent(home, secrets=secrets)
    agent.url = f"http://127.0.0.1:{port}"
    app = LocalAccessGuard(
        create_app(agent),  # pyright: ignore[reportArgumentType] - an ASGI app
        allowed_hosts=local_hosts(port),
        secrets=secrets,
        app_name="the TGZR agent",
        public_paths={"/health"},
    )
    clients = agent.clients

    class AgentServer(uvicorn.Server):
        def handle_exit(self, sig: int, frame: Any) -> None:
            # The clients start stopping now (a Ctrl-C kills them). The server's graceful
            # stop waits for the desktop's events stream, which their last `closing` ends.
            clients.close(force=sig == signal.SIGINT)
            agent.broker.cancel_sign_ins()  # a pending sign-in request would hold the stop
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="off",
        timeout_graceful_shutdown=5,  # open SSE streams would hold a shutdown forever
    )
    return AgentServer(config), agent


AGENT_LOG_BYTES = 2_000_000


def agent_log_file(home: Path) -> Path:
    return home / "agent" / "logs" / "agent.log"


def log_to_file(home: Path) -> logging.Handler:
    """The agent's own errors (an unexpected exception behind a 500, a failing route)
    go to ``<home>/agent/logs/agent.log``: a spawned agent's stderr goes nowhere."""
    path = agent_log_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=AGENT_LOG_BYTES, backupCount=2, encoding="utf-8")
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    for name in ("uvicorn.error", "tgzr"):
        logger = logging.getLogger(name)
        logger.addHandler(handler)
        if logger.level == logging.NOTSET or logger.level > logging.WARNING:
            logger.setLevel(logging.WARNING)
    return handler


def _unlog(handler: logging.Handler) -> None:
    for name in ("uvicorn.error", "tgzr"):
        logging.getLogger(name).removeHandler(handler)
    handler.close()


def serve(home: Path, port: int = 0, on_server: Callable[[Any], None] | None = None) -> int:
    """Run the agent until stopped (the ``tgzr agent`` command). ``on_server``
    gets the uvicorn server before it starts (tests stop it with ``should_exit``)."""
    (home / "agent").mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(home / "agent" / "agent.lock"), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        raise AlreadyRunning(f"an agent already runs for {home}") from None
    try:
        server, agent = build_server(home, port=port)
        log_handler = log_to_file(home)  # after uvicorn's own logging configuration
        agent.stop_server = lambda: setattr(server, "should_exit", True)
        if on_server is not None:
            on_server(server)
        stop = threading.Event()

        def announce() -> None:
            while not server.started and not stop.is_set():
                time.sleep(0.05)
            if server.started:
                write_json(instance_file(home), {"port": server.config.port, "pid": os.getpid()})

        def daily_gc() -> None:
            while not stop.wait(GC_INTERVAL):
                try:
                    agent.gc()
                except Exception as e:  # noqa: BLE001 - GC must never stop the agent
                    logging.getLogger("tgzr.edge.agent").warning("GC failed: %s", e)

        threading.Thread(target=announce, daemon=True).start()
        threading.Thread(target=daily_gc, daemon=True).start()
        agent.clients.start_background()
        try:
            server.run()
        finally:
            stop.set()
            agent.clients.shutdown()
            instance_file(home).unlink(missing_ok=True)
            _unlog(log_handler)
        return 0
    finally:
        lock.release()


WAITING_FOR_STOPPING_AGENT = "waiting for the previous TGZR to finish closing its orgs..."


def running(home: Path) -> Instance | None:
    """The home's agent, if it runs and answers; never starts one."""
    found = instance(home)
    return found if found is not None and _healthy(found) else None


def ensure_running(home: Path, timeout: float = 20, on_wait: Callable[[str], None] | None = None) -> Instance:
    """The running agent, started (detached) when there is none: the ``tgzr``
    commands and the desktop start it on demand. An agent still stopping (the desktop's
    Quit) holds its lock until its clients are stopped: the new one is started
    again once that lock is free, and ``on_wait`` is told once (a sentence for the
    user, e.g. printed in the terminal)."""
    found = instance(home)
    if found is not None and _healthy(found):
        return found
    proc = _spawn(home)
    deadline = time.monotonic() + timeout
    told = False
    while time.monotonic() < deadline:
        found = instance(home)
        if found is not None and _healthy(found):
            return found
        if proc.poll() is not None:
            if _lock_free(home):
                proc = _spawn(home)  # it lost the lock to a stopping agent, now gone
            elif not told and on_wait is not None:
                told = True
                on_wait(WAITING_FOR_STOPPING_AGENT)
        time.sleep(0.1)
    raise TimeoutError(f"the agent did not start within {timeout:.0f}s")


def console_python(executable: str | None = None) -> str:
    """The console interpreter: python.exe for pythonw.exe (the windowless one the tgzr
    executable runs), which Windows never gives a console, hidden or not."""
    exe = Path(executable or sys.executable)
    if exe.name.lower() == "pythonw.exe" and (python := exe.with_name("python.exe")).is_file():
        return str(python)
    return str(exe)


def _spawn(home: Path) -> subprocess.Popen[Any]:
    flags: dict[str, Any] = {}
    if sys.platform == "win32":
        # A hidden console, not none (DETACHED_PROCESS, or pythonw.exe): the console programs
        # the agent starts (org clients' python.exe, uv) share it instead of each opening a
        # console window. CREATE_NO_WINDOW needs a console program: python.exe.
        flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        flags["start_new_session"] = True
    return subprocess.Popen(
        [console_python(), "-m", "tgzr.edge.agent", "--home-dir", str(home), "agent"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **flags,
    )


def _lock_free(home: Path) -> bool:
    lock = FileLock(str(home / "agent" / "agent.lock"), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        return False
    lock.release()
    return True


def _healthy(inst: Instance) -> bool:
    try:
        return httpx.get(inst.url + "/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False
