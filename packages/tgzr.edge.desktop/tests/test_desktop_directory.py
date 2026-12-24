"""A fresh home gets the org directory's default org (tgzr.www.org_index)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from tgzr.edge.desktop import cli, directory
from tgzr.edge.desktop.directory import DirectoryError, fetch_default_org, resolve_default_org
from tgzr.edge.home_manager import Home


@pytest.fixture
def org_directory(monkeypatch):
    """A local directory: set ``answer`` (a dict, or an int for an HTTP error); TGZR_ORG_DIRECTORY names it."""

    class State:
        answer: object = {"format": 1, "org": None}
        calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            State.calls += 1
            if self.path != "/v1/default-org":
                self.send_error(404)
                return
            if isinstance(State.answer, int):
                self.send_error(State.answer)
                return
            body = State.answer if isinstance(State.answer, bytes) else json.dumps(State.answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    State.url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv(directory.DIRECTORY_ENV, State.url)
    yield State
    server.shutdown()
    server.server_close()


@pytest.fixture
def no_agent(monkeypatch):
    """`--headless` runs no agent: the agent's main is recorded."""
    from tgzr.edge.agent import cli as agent_cli

    seen = []
    monkeypatch.setattr(agent_cli, "main", lambda argv: seen.append(argv) or 0)
    return seen


def test_the_directory_answer(org_directory):
    assert fetch_default_org() is None
    org_directory.answer = {"format": 1, "org": {"url": "https://acme.example.org/", "name": "ACME"}}
    assert fetch_default_org() == "https://acme.example.org"


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ({"format": 2, "org": None}, "format 2; this tgzr reads format 1: update tgzr"),
        ({"format": 1, "org": {"url": "http://plain.example.org"}}, "no https org URL"),
        ({"format": 1, "org": {"name": "no url"}}, "no https org URL"),
        (b"<html>", "did not answer JSON"),
        (503, "answered HTTP 503"),
    ],
)
def test_a_bad_directory_answer_is_an_error(org_directory, answer, says):
    org_directory.answer = answer
    with pytest.raises(DirectoryError, match=says.replace("(", r"\(")):
        fetch_default_org()


def test_an_unreachable_directory_is_an_error():
    with pytest.raises(DirectoryError, match="could not reach the org directory"):
        fetch_default_org("http://127.0.0.1:1", timeout=2)


def test_a_fresh_home_gets_the_default_org_once(tmp_path, org_directory, no_agent):
    org_directory.answer = {"format": 1, "org": {"url": "https://acme.example.org"}}
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 0
    home = Home.open(tmp_path / "h")
    assert [o.url for o in home.orgs()] == ["https://acme.example.org"]
    assert not home.default_org_pending
    home.remove_org("https://acme.example.org")
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 0
    assert home.orgs() == [] and org_directory.calls == 1  # read once, when the home was new


def test_no_default_org_starts_without_one(tmp_path, org_directory, no_agent):
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 0
    home = Home.open(tmp_path / "h")
    assert home.orgs() == [] and not home.default_org_pending


def test_an_org_on_the_command_line_skips_the_directory(tmp_path, org_directory, no_agent):
    opts = cli.parse_options(["--headless", "--org", "https://b.example.org"], str(tmp_path / "h"))
    assert cli.run(opts) == 0
    home = Home.open(tmp_path / "h")
    assert [o.url for o in home.orgs()] == ["https://b.example.org"]
    assert org_directory.calls == 0 and not home.default_org_pending


def test_an_existing_home_is_not_asked(tmp_path, org_directory, no_agent):
    Home.create(tmp_path / "h")
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 0
    assert org_directory.calls == 0


def test_headless_fails_when_the_directory_does_and_tries_again_next_start(tmp_path, org_directory, no_agent, capsys):
    org_directory.answer = 503
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 1
    assert "answered HTTP 503" in capsys.readouterr().err and no_agent == []
    home = Home.open(tmp_path / "h")
    assert home.default_org_pending
    org_directory.answer = {"format": 1, "org": {"url": "https://acme.example.org"}}
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--headless"]) == 0
    assert [o.url for o in home.orgs()] == ["https://acme.example.org"] and not home.default_org_pending


def test_web_fails_too(tmp_path, org_directory, monkeypatch, capsys):
    org_directory.answer = 503
    monkeypatch.setattr(cli, "_agent_client", lambda home: pytest.fail("no agent when the directory failed"))
    assert cli.main(["--home-dir", str(tmp_path / "h"), "--web"]) == 1
    assert "answered HTTP 503" in capsys.readouterr().err


def test_the_window_gets_the_error_for_its_dialog(tmp_path, org_directory, monkeypatch):
    from tgzr.edge.desktop import window

    org_directory.answer = 503
    seen = []
    monkeypatch.setattr(cli, "_agent_client", lambda home: object())
    monkeypatch.setattr(
        window, "run_window", lambda opts, client, directory_error="": seen.append(directory_error) or 0
    )
    assert cli.main(["--home-dir", str(tmp_path / "h")]) == 0
    assert seen and "answered HTTP 503" in seen[0]


def test_an_org_added_meanwhile_ends_the_wait(tmp_path):
    home = Home.create(tmp_path / "h")
    home.default_org_pending = True
    home.add_org("https://manual.example.org")
    assert resolve_default_org(home, fetch=lambda: pytest.fail("not asked")) is None
    assert not home.default_org_pending
