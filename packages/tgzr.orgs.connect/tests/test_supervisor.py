"""The minimal reactor supervisor (V3-D55): tokens in files, restarts, removals, upgrades."""

from __future__ import annotations

import os
import stat
import sys
import time

import pytest
from tgzr.orgs.connect import FileTokens, LoginError
from tgzr.orgs.connect.supervisor import Supervised, Supervisor

# A stand-in reactor: records its token and environment, then lives (or exits at once with EXIT_NOW).
REACTOR = (
    "import os, sys, time, pathlib\n"
    "tok = pathlib.Path(os.environ['TGZR_REACTOR_TOKEN_FILE']).read_text()\n"
    "pathlib.Path('seen.txt').write_text(tok + '|' + os.environ['TGZR_REACTOR_NAME'] + '|'"
    " + os.environ.get('TGZR_REACTOR_CLIENT_SECRET', '-'))\n"
    "sys.exit(3) if pathlib.Path('EXIT_NOW').exists() else time.sleep(60)\n"
)


@pytest.fixture
def sup(tmp_path, monkeypatch):
    monkeypatch.setenv("TGZR_REACTOR_CLIENT_SECRET", "must-not-leak")
    wanted = [Supervised("bridge", "acme.bridge", "1.0")]
    minted: list[str] = []

    def mint(name: str) -> tuple[str, float]:
        minted.append(name)
        return f"token-{len(minted)}", 30.0

    s = Supervisor(
        "https://org.test", lambda: list(wanted), mint, tmp_path, command=lambda spec: [sys.executable, "-c", REACTOR]
    )
    yield s, wanted, minted, tmp_path
    for r in s.running.values():
        s._stop(r)


def _until(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met")


def test_a_reactor_starts_with_a_token_file_and_no_secret(sup):
    s, _, minted, tmp = sup
    s.step(now=0)
    seen = tmp / "bridge" / "seen.txt"
    _until(seen.exists)
    assert seen.read_text() == "token-1|bridge|-"  # the client secret never reaches the reactor
    assert stat.S_IMODE(os.stat(tmp / "bridge" / "token").st_mode) == 0o600
    s.step(now=5)  # the token is fresh: not minted again
    assert minted == ["bridge"]
    s.step(now=11)  # a third of its 30 s life: rewritten
    assert minted == ["bridge", "bridge"] and (tmp / "bridge" / "token").read_text() == "token-2"


def test_an_exited_reactor_restarts_with_a_backoff(sup):
    s, _, _, tmp = sup
    (tmp / "bridge").mkdir()
    (tmp / "bridge" / "EXIT_NOW").write_text("")
    s.step(now=0)
    r = s.running["bridge"]
    _until(lambda: r.popen is not None and r.popen.poll() is not None)
    s.step(now=1)
    assert r.popen is None and r.next_start == 1 + 2.0  # first failure: 2 s
    s.step(now=2)
    assert r.popen is None  # still waiting
    (tmp / "bridge" / "EXIT_NOW").unlink()
    s.step(now=3.5)
    assert r.popen is not None and r.popen.poll() is None


def test_a_removed_reactor_stops_and_a_new_version_restarts(sup):
    s, wanted, _, _ = sup
    s.step(now=0)
    first = s.running["bridge"].popen
    wanted[0] = Supervised("bridge", "acme.bridge", "1.1")
    s.step(now=1)
    assert first.poll() is not None and s.running["bridge"].spec.version == "1.1"
    second = s.running["bridge"].popen
    wanted.clear()
    s.step(now=2)
    assert second.poll() is not None and s.running == {}


def test_file_tokens_follow_the_file(tmp_path):
    path = tmp_path / "token"
    tokens = FileTokens(path)
    with pytest.raises(LoginError, match="supervisor"):
        tokens.access_token()
    path.write_text("a\n")
    assert tokens.access_token() == "a"
    time.sleep(0.01)
    path.write_text("b")
    os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
    assert tokens.access_token() == "b"


def test_a_supervised_reactor_reads_its_token_file(tmp_path, monkeypatch):
    settings_module = pytest.importorskip("tgzr.orgs.reactors.sdk.settings")  # Python 3.12+: absent on 3.10
    ReactorSettings = settings_module.ReactorSettings

    monkeypatch.delenv("TGZR_REACTOR_CLIENT_ID", raising=False)
    settings = ReactorSettings(org_url="https://org.test", token_file=tmp_path / "token", _env_file=None)
    assert isinstance(settings.token_source(), FileTokens)
