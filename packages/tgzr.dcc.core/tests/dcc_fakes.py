"""Fakes for the DCC tests: a "DCC" that is this Python, plugins, an agent."""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from tgzr.dcc.core.catalog import build_catalog
from tgzr.dcc.core.launcher import DccInstall, DccLauncher
from tgzr.dcc.core.plugins import DccPlugin
from tgzr.dcc.core.registry import ProbeCache
from tgzr.dcc.core.runtime import DccContext


class FakeLauncher(DccLauncher):
    """Installs are marker files (their mtime keys the probe cache); the probe
    and the launch run this Python. ``versions`` maps a marker file to the
    version its probe reports."""

    name = "fakedcc"
    title = "FakeDCC"

    def __init__(self, installs: dict[Path, str]) -> None:
        self.installs = installs
        self.probes = 0

    def find_installs(self) -> list[DccInstall]:
        return [DccInstall(name=self.name, executable=p) for p in self.installs]

    def probe_argv(self, install: DccInstall, script: str) -> list[str]:
        self.probes += 1
        return [sys.executable, "-c", script]

    def probe(self, install: DccInstall):  # type: ignore[override]
        result = super().probe(install)
        return result.model_copy(update={"dcc_version": self.installs[Path(install.executable)]})

    def launch_argv(
        self, install: DccInstall, bootstrap: Path, files: list[Path], *, background: bool = False
    ) -> list[str]:
        return [sys.executable, *(["--background"] if background else []), str(bootstrap), *[str(f) for f in files]]


def use_launchers(agent: Any, launchers: dict[str, DccLauncher]) -> None:
    """The agent's launcher catalog from these launchers, probed in this process
    (instead of a ``launchers`` environment built from the org's lock)."""
    agent.launcher_catalog_override = lambda _org, _entity: build_catalog(launchers, ProbeCache(agent.home))


class GoodPlugin(DccPlugin):
    name = "good"
    unregistered = 0

    def register(self, ctx: DccContext) -> None:
        ctx.menu("Do good", "fake.do_good")
        ctx.add_cleanup(lambda: setattr(GoodPlugin, "cleaned", True))

    def unregister(self) -> None:
        GoodPlugin.unregistered += 1


class BrokenRegisterPlugin(DccPlugin):
    name = "broken"

    def register(self, ctx: DccContext) -> None:
        ctx.menu("Half done", "fake.half")  # undone when register fails
        raise RuntimeError("cannot register")


class FutureApiPlugin(DccPlugin):
    name = "future"
    dcc_api = ">=2,<3"

    def register(self, ctx: DccContext) -> None:  # pragma: no cover - refused before
        raise AssertionError("must not register")


class OptInPlugin(DccPlugin):
    name = "optin"
    default_enabled = False

    def register(self, ctx: DccContext) -> None:
        ctx.menu("Opt in", "fake.optin")


NOT_A_PLUGIN = object()


class FakeAgent:
    """An agent's ``/run`` and ``/tokens`` endpoints, recording the calls."""

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        agent = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                self._json(401, {"error": "not signed in"})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/run":
                    agent.runs.append(body)
                    self._json(200, {"id": f"run{len(agent.runs)}", "pid": 1, "note": ""})
                else:
                    self._json(404, {"error": "not found"})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
