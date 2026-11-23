"""The one local access guard."""

from __future__ import annotations

import keyring
import pytest
from keyring.backend import KeyringBackend
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocket
from tgzr.libs.localserver import (
    LINK_PATH,
    LaunchTokens,
    LocalAccessGuard,
    Principal,
    Secrets,
    forget_user_secret,
    local_hosts,
    reloader,
    user_secret,
)

PORT = 45678
HOST = f"127.0.0.1:{PORT}"


async def whoami(request: Request) -> JSONResponse:
    principal = request.scope.get("state", {}).get("principal")
    return JSONResponse({"kind": principal.kind if principal else None, "name": principal.name if principal else None})


async def ws(websocket: WebSocket) -> None:
    await websocket.accept()
    await websocket.send_text("hi")
    await websocket.close()


def _client(**kw) -> tuple[TestClient, LocalAccessGuard]:
    app = Starlette(routes=[Route("/", whoami), Route("/health", whoami), WebSocketRoute("/ws", ws)])
    guard = LocalAccessGuard(app, allowed_hosts=local_hosts(PORT), **kw)
    return TestClient(guard, base_url=f"http://{HOST}"), guard


def test_wrong_host_is_refused():
    client, _ = _client()
    r = client.get("/", headers={"host": "evil.example:80"})
    assert r.status_code == 403
    assert "Host" in r.text


def test_bearer_secrets_name_their_principal():
    secrets = Secrets()
    user = secrets.add(Principal("user", "tgzr"))
    child = secrets.add(Principal("process", "p1", {"org": "https://a"}))
    client, _ = _client(secrets=secrets)
    assert client.get("/", headers={"authorization": f"Bearer {user}"}).json() == {"kind": "user", "name": "tgzr"}
    assert client.get("/", headers={"authorization": f"Bearer {child}"}).json()["kind"] == "process"
    assert client.get("/", headers={"authorization": "Bearer nope"}).status_code == 403
    assert client.get("/").status_code == 403
    secrets.revoke(child)
    assert client.get("/", headers={"authorization": f"Bearer {child}"}).status_code == 403


def test_launch_token_once_then_cookie():
    tokens = LaunchTokens()
    client, guard = _client(launch_tokens=tokens, frame_ancestors=["http://127.0.0.1:1"])
    token = tokens.issue()
    r = client.get(f"/?launch={token}&x=1")
    assert r.status_code == 200
    assert "location.replace" in r.text and "launch" not in r.text.split("location.replace")[1]
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Domain" not in cookie
    assert r.headers["content-security-policy"] == "frame-ancestors http://127.0.0.1:1"
    assert client.get("/").json()["kind"] == "browser"  # the cookie jar now has it
    client.cookies.clear()
    assert client.get(f"/?launch={token}").status_code == 403  # used once
    expired = tokens.issue(ttl=-1)
    assert client.get(f"/?launch={expired}").status_code == 403


def test_csp_defaults_to_none_and_public_paths():
    client, _ = _client(public_paths={"/health"})
    r = client.get("/health")
    assert r.status_code == 200
    assert r.headers["content-security-policy"] == "frame-ancestors 'none'"


def test_websocket_handshake_is_checked():
    secrets = Secrets()
    secret = secrets.add(Principal("user"))
    client, _ = _client(secrets=secrets)
    with client.websocket_connect("/ws", headers={"authorization": f"Bearer {secret}", "host": HOST}) as s:
        assert s.receive_text() == "hi"
    with pytest.raises(Exception):  # noqa: B017 - closed with 1008
        with client.websocket_connect("/ws", headers={"host": HOST}) as s:
            s.receive_text()


def test_launch_link():
    tokens = LaunchTokens()
    client, _ = _client(
        launch_tokens=tokens, link_secret="L", link_url=lambda: f"http://{HOST}/?launch={tokens.issue()}"
    )
    assert client.get(LINK_PATH).status_code == 403
    url = client.get(LINK_PATH, headers={"authorization": "Bearer L"}).json()["url"]
    assert client.get(url.replace(f"http://{HOST}", "")).status_code == 200
    with pytest.raises(ValueError):
        _client(link_secret="L")


class _MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.data:
            raise keyring.errors.PasswordDeleteError(username)
        del self.data[(service, username)]


@pytest.fixture
def memory_keyring():
    before = keyring.get_keyring()
    backend = _MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(before)


def test_user_secret_lives_in_the_keyring(memory_keyring):
    assert user_secret(create=False) is None
    secret = user_secret()
    assert secret and memory_keyring.data[("tgzr.agent", "user-secret")] == secret
    assert user_secret() == secret
    forget_user_secret()
    forget_user_secret()  # twice is fine
    assert user_secret(create=False) is None


def test_reload_child_reads_its_own_variable(monkeypatch):
    monkeypatch.setattr(reloader, "_children", {})
    monkeypatch.setenv("TGZR_RELOAD_X", '{"port": 1, "cookie_secret": "c", "link_secret": "l", "run": 1}')
    child = reloader.reload_child("TGZR_RELOAD_X")
    assert child is not None and child.first and child.port == 1
    import os

    assert "TGZR_RELOAD_X" not in os.environ  # taken out: children of the child never see it
    assert reloader.reload_child("TGZR_RELOAD_X") is child
    assert reloader.reload_child("TGZR_RELOAD_Y") is None
