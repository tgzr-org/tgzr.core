"""``python -m tgzr.edge.nice_client``: one org's client, started by the agent.

The launch and ready protocol is ``tgzr.edge.agent``'s ``CLIENT_PROTOCOL.md``:

1. the org, home and agent come from ``TGZR_ORG``, ``TGZR_HOME``,
   ``TGZR_AGENT_URL`` / ``TGZR_AGENT_SECRET`` (``--org`` and ``--home-dir``
   override the first two, for development);
2. load the app plugins and run their ``@setup``;
3. serve the UI on a free ``127.0.0.1`` port behind the local access guard
   (``TGZR_CLIENT_LINK_SECRET`` is the agent's bearer for one-time links and
   ``POST /_tgzr/shutdown``);
4. once it accepts connections, ``POST /clients/ready`` to the agent (no
   ``instance.json`` polling); a failure before that is reported with
   ``POST /clients/failed`` and a non-zero exit (the agent then falls back once
   to the previous UI environment);
5. then the apps' ``@startup`` handlers, the user documents' sync and push.

Window modes: ``--window none`` (served for the desktop, the default),
``--window browser`` (development: opens the browser, with ``--reload``),
``--no-ui`` (services only, headless). ``TGZR_DESKTOP=1`` says a desktop window
shows this client (Host kind ``desktop``). ``--check`` imports the UI and the
plugins, prints a JSON report and exits.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from tgzr.edge.nice_client import __version__

log = logging.getLogger("tgzr.edge.nice_client")

ENV_RELOAD = "TGZR_RELOAD_CLIENT"
STOP_TIMEOUT = 2  # seconds the UI server waits for open connections when it stops


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    env = os.environ
    p = argparse.ArgumentParser(prog="python -m tgzr.edge.nice_client", description="One org's TGZR client.")
    p.add_argument(
        "--window",
        choices=("none", "browser"),
        default=env.get("TGZR_CLIENT_WINDOW") or "none",
        help="none: served for the TGZR desktop (default); browser: open a browser tab (development)",
    )
    p.add_argument("--no-ui", action="store_true", help="services only, no UI server (headless work)")
    p.add_argument("--reload", action="store_true", help="development: restart when a tgzr Python file changes")
    p.add_argument("--check", action="store_true", help="print a JSON report of the client and its plugins, then exit")
    p.add_argument("--port", type=int, default=0, help="local port (default: a free one)")
    p.add_argument("--org", default=env.get("TGZR_ORG", ""), help="the org URL (env TGZR_ORG)")
    p.add_argument("--home-dir", default=env.get("TGZR_HOME", ""), help="the tgzr home (env TGZR_HOME)")
    return p.parse_args(list(argv) if argv is not None else None)


def check() -> dict[str, Any]:
    """What ``--check`` reports. Importing the UI proves the environment can run the client."""
    import tgzr.edge.nice_client.ui  # noqa: F401
    from tgzr.edge.nice_client.app_manager import builtin_apps
    from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION, load_plugins

    report = load_plugins()
    return {
        "client_version": __version__,
        "client_api": CLIENT_API_VERSION,
        "builtin": [p.app.name for p in builtin_apps()],
        "loaded": [
            {
                "entry_point": p.entry_point,
                "distribution": p.distribution,
                "version": p.version,
                "name": p.app.name,
                "title": p.app.title,
                "client_api": p.app.client_api,
                "pages": list(p.app.pages),
                "widgets": [p.app.widget_id(w) for w in p.app.widgets],
            }
            for p in report.loaded
        ],
        "refused": [
            {"entry_point": r.entry_point, "distribution": r.distribution, "version": r.version, "reason": r.reason}
            for r in report.refused
        ],
    }


def _person(agent_client: Any, org: str) -> str | None:
    """Who this client is for: whoever is signed in now, None for nobody."""
    from tgzr.edge.agent.client import AgentError

    try:
        return agent_client.person(org)
    except (AgentError, httpx.TransportError) as e:
        log.info("nobody is signed in to %s: %s", org, e)
        return None


def _once(ask: Callable[[], None]) -> Callable[[], None]:
    """``ask`` in the background, the first time only: every request meets the refused token."""
    asked = threading.Lock()

    def work() -> None:
        try:
            ask()
        except Exception:  # noqa: BLE001 - the client goes on refusing the token
            log.exception("could not ask the agent to start this client again")
            asked.release()

    def start() -> None:
        if asked.acquire(blocking=False):
            log.info("somebody else signed in: this client starts again")
            threading.Thread(target=work, name="tgzr-another-person", daemon=True).start()

    return start


def build_runtime(args: argparse.Namespace, environ: dict[str, str] | None = None) -> Any:
    """The client's :class:`~.runtime.ClientRuntime` from the arguments and the
    agent's environment variables. Without an agent (development), the
    session uses ``BrokerTokenSource`` anyway and reports "not signed in"."""
    from tgzr.edge.agent.client import AgentClient, AgentError, BrokerTokenSource
    from tgzr.edge.nice_client.agent import ClientAgent
    from tgzr.edge.nice_client.person import PersonTokens
    from tgzr.edge.nice_client.runtime import ClientRuntime
    from tgzr.edge.nice_client.session import ClientSession
    from tgzr.edge.nice_client.ui_env import UiEnvironment

    env = dict(os.environ if environ is None else environ)
    org = args.org.rstrip("/")
    agent: ClientAgent | None = None
    session: ClientSession | None = None
    person: str | None = None
    try:
        agent_client = AgentClient.from_env(env)
    except AgentError:
        agent_client = None
        log.warning("not started by the TGZR agent: no tokens, no Host desktop, no run in context")
    if agent_client is not None:
        agent = ClientAgent(agent_client, org)
        person = _person(agent_client, org)
        start_again = _once(agent.restart)
        agent.guard = lambda tokens: PersonTokens(tokens, person, start_again)
        session = ClientSession(org, agent.guard(BrokerTokenSource(agent_client, org)), agent=agent)
        agent.session = session
    window = "headless" if args.no_ui else args.window
    rt = ClientRuntime(
        org_url=org,
        session=session,
        agent=agent,
        home=Path(args.home_dir).expanduser().absolute() if args.home_dir else None,
        person=person,
        window=window,
        desktop=env.get("TGZR_DESKTOP") == "1" and window == "none",
        lock_hash=env.get("TGZR_LOCK_HASH", ""),
        dev_repo=env.get("TGZR_DEV_REPO", ""),
    )
    rt.ui_env = UiEnvironment(rt)
    return rt


def _when_started(server: Any, action: Callable[[], None]) -> None:
    def wait() -> None:
        while not getattr(server, "started", False):
            if getattr(server, "should_exit", False):
                return
            time.sleep(0.05)
        action()

    threading.Thread(target=wait, daemon=True).start()


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    if args.check:
        json.dump(check(), sys.stdout)
        sys.stdout.write("\n")
        return
    if not args.org:
        sys.exit("tgzr.edge.nice_client: no org: start it from TGZR (or give --org / TGZR_ORG)")
    from tgzr.libs.localserver.reloader import reload_child, supervise

    if args.reload and reload_child(ENV_RELOAD) is None:
        cmd = [sys.executable, "-m", "tgzr.edge.nice_client", *(argv if argv is not None else sys.argv[1:])]
        sys.exit(supervise(cmd, port=args.port, name="tgzr.edge.nice_client", env_var=ENV_RELOAD))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    rt = build_runtime(args)
    try:
        _run(args, rt)
    except SystemExit:
        raise
    except Exception as e:  # a failed start: the agent falls back once to the previous environment
        log.exception("the client failed to start")
        if rt.agent is not None:
            rt.agent.failed(f"the client failed to start: {type(e).__name__}: {e}")
        sys.exit(1)


def _setup_apps(rt: Any) -> Any:
    from tgzr.edge.nice_client.app_manager import NiceAppManager
    from tgzr.edge.nice_client.plugins import load_plugins

    apps = NiceAppManager(load_plugins())
    import nicegui

    apps.setup(rt, nicegui_app=nicegui.app)
    for r in apps.report.refused:
        log.warning("plugin refused: %s (%s)", r.entry_point, r.reason)
    return apps


def _run(args: argparse.Namespace, rt: Any) -> None:
    import asyncio

    from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION

    apps = _setup_apps(rt)
    if rt.window == "headless":
        _run_headless(rt, apps)
        return

    import webbrowser

    import uvicorn
    from nicegui import core as nicegui_core
    from tgzr.edge.nice_client.ui import GIVE_UP_AFTER, STOPPED_MESSAGE, create_app
    from tgzr.libs.localserver import LaunchTokens, local_hosts
    from tgzr.libs.localserver.reloader import reload_child
    from tgzr.libs.localserver.stop_notice import NoticeServer

    child = reload_child(ENV_RELOAD)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", child.port if child else args.port))
    port = sock.getsockname()[1]
    launch_tokens = LaunchTokens()
    link_secret = os.environ.get("TGZR_CLIENT_LINK_SECRET") or (child.link_secret if child else None)
    server: NoticeServer | None = None

    def stop() -> None:
        if server is not None:
            server.should_exit = True

    rt.stop = stop
    app = create_app(
        rt,
        launch_tokens=launch_tokens,
        allowed_hosts=local_hosts(port),
        cookie_name=f"tgzr_client_{port}",
        link_secret=link_secret,
        cookie_secret=child.cookie_secret if child else None,
        give_up_after=None if child else GIVE_UP_AFTER,
    )
    # A bounded clean stop: an open connection (a page's WebSocket, a stream) must not hold
    # the agent's Quit; the apps' shutdown handlers run after it.
    config = uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=STOP_TIMEOUT)
    server = NoticeServer(config, stop_message=None if child else STOPPED_MESSAGE)

    def ready() -> None:
        log.info("ready on 127.0.0.1:%s (%s)", port, rt.org_url)
        if rt.agent is not None:
            try:
                rt.agent.ready(port, __version__, CLIENT_API_VERSION)
            except Exception as e:  # noqa: BLE001 - the agent will time out and say so
                log.error("could not tell the agent this client is ready: %s", e)
        restarted = child is not None and not child.first
        if rt.window == "browser" and not restarted:
            webbrowser.open(f"http://127.0.0.1:{port}/?launch={launch_tokens.issue()}")
        if rt.session is not None:
            threading.Thread(target=rt.session.signed_in, name="tgzr-signed-in", daemon=True).start()
        asyncio.run_coroutine_threadsafe(apps.startup(), nicegui_core.loop)  # type: ignore[arg-type]

    _when_started(server, ready)
    server.run(sockets=[sock])


def _run_headless(rt: Any, apps: Any) -> None:
    """``--no-ui``: the apps' services and startup handlers, no UI server."""
    import asyncio

    from tgzr.edge.nice_client.ui import prepare

    prepare(rt)
    if rt.agent is not None:
        try:
            from tgzr.edge.nice_client.plugins import CLIENT_API_VERSION

            rt.agent.ready(0, __version__, CLIENT_API_VERSION)
        except Exception as e:  # noqa: BLE001
            log.error("could not tell the agent this client is ready: %s", e)
    if rt.session is not None:
        rt.session.signed_in()
    stop = threading.Event()
    rt.stop = stop.set

    async def run() -> None:
        await apps.startup()
        while not stop.is_set():
            await asyncio.sleep(0.5)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":  # pragma: no cover
    main()
