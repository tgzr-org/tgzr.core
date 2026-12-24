"""Fakes for the agent's tests: an in-memory keyring, a file token store
shared by processes, a recording builder and a fake org over real HTTP."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import keyring
from filelock import FileLock
from keyring.backend import KeyringBackend
from tgzr.orgs.connect import Tokens


class MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.data:
            raise keyring.errors.PasswordDeleteError(username)
        del self.data[(service, username)]


class FileTokenStore:
    """A TokenStore in a JSON file, so several processes share it like the keyring."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _all(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def load(self, org_url: str) -> Tokens | None:
        raw = self._all().get(org_url)
        return Tokens(**raw) if raw else None

    def save(self, org_url: str, tokens: Tokens) -> None:
        with FileLock(str(self.path) + ".lock"):
            data = self._all()
            data[org_url] = asdict(tokens)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.path)

    def delete(self, org_url: str) -> None:
        with FileLock(str(self.path) + ".lock"):
            data = self._all()
            data.pop(org_url, None)
            self.path.write_text(json.dumps(data), encoding="utf-8")


class FakeBuilder:
    """Records builds; ``fail`` makes the next builds fail with uv-like text."""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.builds: list[str] = []
        self.envs: list[dict[str, str]] = []
        self.fail: str | None = None
        self._lock = threading.Lock()

    def build(self, req, folder: Path, env, progress) -> None:
        from tgzr.edge.agent import BuildFailed, plain_error

        with self._lock:
            self.builds.append(req.lock_hash)
            self.envs.append(dict(env))
        progress("fake build")
        time.sleep(self.delay)
        (folder / "build.log").open("a").write("fake uv output\n")
        if self.fail:
            raise BuildFailed(plain_error(self.fail), self.fail)
        venv = folder / "venv"
        venv.mkdir()
        (venv / "marker.txt").write_text("x" * 1000)


class FakeOrg:
    """An org with ``/info``, OIDC discovery and a token endpoint."""

    def __init__(self, refresh_delay: float = 0.0) -> None:
        self.refreshes = 0
        self.refresh_delay = refresh_delay
        self.refuse_refresh: tuple[int, dict[str, Any]] | None = None  # (status, body) the IdP answers
        self._count_lock = threading.Lock()
        org = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/info":
                    self._json(200, {"auth": {"issuer": org.url, "client_id": "cid", "audience": "aud", "scopes": []}})
                elif self.path == "/.well-known/openid-configuration":
                    self._json(
                        200,
                        {"issuer": org.url, "token_endpoint": org.url + "/token", "authorization_endpoint": org.url},
                    )
                else:
                    self._json(404, {"detail": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))  # drain the request
                if self.path == "/token" and org.refuse_refresh is not None:
                    self._json(*org.refuse_refresh)
                elif self.path == "/token":
                    with org._count_lock:
                        org.refreshes += 1
                        n = org.refreshes
                    time.sleep(org.refresh_delay)
                    self._json(
                        200, {"access_token": f"access-{n}", "expires_in": 3600, "refresh_token": f"refresh-{n}"}
                    )
                else:
                    self._json(404, {"detail": "not found"})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
