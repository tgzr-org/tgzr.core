"""Layout, slugs, venv chains, locks and the ready signal (no uv)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from tgzr.edge.home_manager import (
    AlreadyRunning,
    AmbiguousOrg,
    ClientSpec,
    Home,
    HomeManager,
    LastLaunch,
    LaunchInProgress,
    LayoutTooNew,
    MissingEnv,
    NoSuchVenv,
    NotAHome,
    OrgUnreachable,
    UnknownOrg,
    client_slug,
    closest_env_file,
    fetch_org_info,
    find_home,
    home_dir_from,
    org_slug,
    parse_launcher_command,
)
from tgzr.libs.package_management import venv_python

ORG = "https://org.example.com"


def _fake_venv(chain, name: str) -> None:
    py = venv_python(chain.path / name / ".venv")
    py.parent.mkdir(parents=True)
    py.write_text("")


@pytest.fixture
def home(tmp_path) -> Home:
    return Home.create(tmp_path / "home")


@pytest.fixture
def chain(home):
    return home.add_org(ORG).client("tgzr.edge.nice_client")


# -- layout ---------------------------------------------------------------------


def test_create_and_open(tmp_path):
    with pytest.raises(NotAHome):
        Home.open(tmp_path)
    home = Home.create(tmp_path / "h")
    assert json.loads((tmp_path / "h" / "tgzr_home.json").read_text()) == {"layout": 1, "launcher": None}
    assert Home.open(tmp_path / "h") == home == Home.create(tmp_path / "h")  # create opens an existing home
    home.launcher_command = ["/py", "-m", "tgzr.edge.launcher"]
    assert Home.open(home.path).launcher_command == ["/py", "-m", "tgzr.edge.launcher"]


def test_newer_layout_is_refused(tmp_path):
    (tmp_path / "tgzr_home.json").write_text('{"layout": 99}')
    with pytest.raises(LayoutTooNew, match="upgrade"):
        Home.open(tmp_path)
    (tmp_path / "tgzr_home.json").write_text("{broken")
    with pytest.raises(NotAHome):
        Home.open(tmp_path)


def test_orgs(home):
    assert home.orgs() == []
    with pytest.raises(UnknownOrg):
        home.org(ORG)
    org = home.add_org(ORG + "/", name="Acme")
    assert org.url == ORG and org.slug == org_slug(ORG) and org.name == "Acme"
    assert home.add_org(ORG).name == "Acme"  # idempotent, keeps the name
    assert home.org(ORG).name == "Acme"
    assert [o.url for o in home.orgs()] == [ORG]
    assert org.etc.is_dir() and org.apps.is_dir() and org.bin.is_dir()
    assert org.clients() == []
    org.client("Tgzr.Edge.Nice-Client").save_spec(ClientSpec("tgzr.edge.nice_client"))
    assert [c.slug for c in org.clients()] == ["tgzr.edge.nice_client"]


def test_slugs():
    assert org_slug("https://Org.Example.com:8443/") == org_slug("https://Org.Example.com:8443")
    assert org_slug("https://org.example.com").startswith("org.example.com-")
    assert client_slug("tgzr.edge.nice_client") == client_slug("Tgzr.Edge.Nice-Client") == "tgzr.edge.nice_client"
    assert client_slug("a__b..c") == "a_b.c"
    for bad in ("", "-x", "a/b", "../x"):
        with pytest.raises(ValueError):
            client_slug(bad)
    with pytest.raises(ValueError):
        org_slug("org.example.com")


def test_spec_roundtrip_and_install_step(chain):
    assert chain.spec is None
    spec = ClientSpec("tgzr.edge.nice_client", ">=0.1,<1", extras=("x>=1",), index_urls=("https://i/simple",))
    chain.save_spec(spec)
    assert chain.spec == spec
    assert spec.install_step().requirements == ("tgzr.edge.nice_client>=0.1,<1", "x>=1")
    dev = spec.merged(editable=["/src/client"], extras=None)
    assert dev.extras == ("x>=1",) and dev.editable == ("/src/client",)
    assert dev.install_step().requirements == ("x>=1",)  # the client comes from its folder
    with pytest.raises(ValueError):
        ClientSpec.from_json({"version": "1"})


# -- venvs ------------------------------------------------------------------------


def test_numbers_include_failing(chain):
    assert chain.next_number() == 1 and chain.current() is None
    _fake_venv(chain, "1")
    _fake_venv(chain, "2")
    chain.mark_failing(2)
    assert chain.names() == ["1", "2_failing"]
    assert chain.next_number() == 3
    (chain.path / "7_failing").mkdir()
    (chain.path / "logs").mkdir()
    assert chain.next_number() == 8


def test_switch_previous_and_prune(chain):
    for n in ("1", "2", "3", "4", "6"):
        _fake_venv(chain, n)
    (chain.path / "5_failing").mkdir()
    (chain.path / "0_failing").mkdir()
    with pytest.raises(NoSuchVenv):
        chain.switch(9)
    chain.switch(4)
    assert chain.current().number == 4 and chain.current_number() == 4
    assert chain.previous_working().number == 3
    assert chain.previous_working(before=2).number == 1
    assert chain.prune() == ["1", "2"]
    assert chain.names() == ["0_failing", "3", "4", "5_failing", "6"]  # failing and newer kept


def test_previous_working_skips_unusable(chain):
    _fake_venv(chain, "1")
    (chain.path / "2").mkdir()  # an unfinished build: no interpreter
    _fake_venv(chain, "3")
    chain.switch(3)
    assert chain.previous_working().number == 1
    chain.mark_failing(3)
    assert chain.current() is None  # the pointer names a renamed venv
    assert chain.previous_working(before=3).number == 1


# -- locks and ready ----------------------------------------------------------------


def test_instance_lock(chain):
    assert not chain.is_running()
    held = chain.instance_lock()
    assert chain.is_running()
    with pytest.raises(AlreadyRunning, match="already running"):
        chain.instance_lock()
    held.release()
    assert not chain.is_running()
    with chain.instance_lock():
        pass


def test_launch_lock_waits_then_gives_up(chain):
    import threading
    import time

    from tgzr.edge.home_manager import LaunchInProgress

    held = chain.launch_lock()
    with pytest.raises(LaunchInProgress, match="in progress"):
        chain.launch_lock(timeout=0.2)
    threading.Timer(0.3, held.release).start()
    t = time.monotonic()
    with chain.launch_lock(timeout=5):  # waits for the other launcher
        assert time.monotonic() - t >= 0.25
    assert not chain.is_running()  # independent of the instance lock


def test_build_lock_makes_build_fail(chain):
    from tgzr.edge.home_manager import BuildError

    with chain.build_lock(), pytest.raises(BuildError, match="build is already running"):
        chain.build([])


def test_ready_signal(chain):
    assert chain.read_instance() is None
    info = chain.report_ready(123, 2, "0.1.0")
    assert chain.read_instance() == info and info.state == "ready" and info.started_at
    assert not list(chain.path.glob(".*.tmp"))  # written through a temp file
    if os.name != "nt":  # Windows has no POSIX modes; the user profile's ACL protects the home
        assert (chain.path / "instance.json").stat().st_mode & 0o077 == 0  # it may hold a launch link
    assert info.url is None
    assert chain.report_ready(123, 2, "0.1.0", url="http://127.0.0.1:1/?launch=t").url.endswith("launch=t")
    assert chain.read_instance().url == "http://127.0.0.1:1/?launch=t"
    (chain.path / "instance.json").write_text('{"pi')  # torn write: not ready
    assert chain.read_instance() is None
    chain.clear_instance()
    chain.clear_instance()
    assert chain.read_instance() is None


def test_request_link(chain):
    import http.server
    import threading

    from tgzr.edge.home_manager import LINK_PATH, NoLink

    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get("Authorization")))
            ok = self.headers.get("Authorization") == "Bearer s3cret"
            body = json.dumps({"url": f"http://127.0.0.1:{port}/?launch=new"} if ok else {}).encode()
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(NoLink, match="gives no link"):
            chain.request_link()  # no ready signal
        chain.report_ready(1, 1, "0.1")
        with pytest.raises(NoLink, match="gives no link"):
            chain.request_link()  # a client without the link endpoint
        chain.report_ready(1, 1, "0.1", port=port, link_secret="s3cret")
        assert "s3cret" not in repr(chain.read_instance())
        assert chain.request_link() == f"http://127.0.0.1:{port}/?launch=new"
        assert seen[-1] == (LINK_PATH, "Bearer s3cret")
        chain.report_ready(1, 1, "0.1", port=port, link_secret="wrong")
        with pytest.raises(NoLink, match="did not give a link"):
            chain.request_link()
    finally:
        server.shutdown()
    chain.report_ready(1, 1, "0.1", port=port, link_secret="s3cret")
    with pytest.raises(NoLink, match="did not give a link"):
        chain.request_link(timeout=2)  # gone


def test_org_file_lock(home):
    org = home.add_org(ORG)
    lock = org.file_lock("etc")
    with lock:
        assert lock.is_locked
    with pytest.raises(ValueError):
        org.file_lock("../x")


# -- .env and home lookup -----------------------------------------------------------


def test_closest_env_file(home, chain, tmp_path, monkeypatch):
    chain.path.mkdir(parents=True)
    (tmp_path / ".env").write_text("ABOVE=1")  # above the home: never used
    monkeypatch.chdir(chain.path)
    assert closest_env_file(chain.path) is None
    (home.path / ".env").write_text("A=1")
    assert closest_env_file(chain.path) == home.path / ".env"
    (chain.org.path / ".env").write_text("A=2")
    assert closest_env_file(chain.path) == chain.org.path / ".env"
    assert closest_env_file(home.path) == home.path / ".env"
    # PWD plays no part.
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / ".env").write_text("X=1")
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert closest_env_file(chain.path) == chain.org.path / ".env"
    with pytest.raises(ValueError):
        closest_env_file(tmp_path, home.path)


def test_find_home_and_home_dir_from(home, chain, tmp_path, monkeypatch):
    chain.path.mkdir(parents=True)
    assert find_home(chain.path) == home.path
    assert find_home(tmp_path) is None
    monkeypatch.delenv("TGZR_HOME", raising=False)
    assert home_dir_from(None) == Path.home() / "tgzr_home"
    monkeypatch.setenv("TGZR_HOME", str(tmp_path / "env"))
    assert home_dir_from(None) == tmp_path / "env"
    assert home_dir_from(tmp_path / "flag") == tmp_path / "flag"


# -- HomeManager --------------------------------------------------------------------


def test_from_env(home, monkeypatch):
    for k in ("TGZR_HOME", "TGZR_ORG", "TGZR_CLIENT", "TGZR_LAUNCHER"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(MissingEnv, match="TGZR_HOME, TGZR_ORG, TGZR_CLIENT"):
        HomeManager.from_env()
    monkeypatch.setenv("TGZR_HOME", str(home.path))
    monkeypatch.setenv("TGZR_ORG", ORG)
    with pytest.raises(MissingEnv, match="TGZR_CLIENT"):
        HomeManager.from_env()
    monkeypatch.setenv("TGZR_CLIENT", "tgzr.edge.nice_client")
    with pytest.raises(UnknownOrg):
        HomeManager.from_env()
    home.add_org(ORG)
    hm = HomeManager.from_env()
    assert hm.client.slug == "tgzr.edge.nice_client" and hm.org.url == ORG
    assert hm.subprocess_env() == {"TGZR_HOME": str(home.path), "TGZR_ORG": ORG, "TGZR_CLIENT": "tgzr.edge.nice_client"}
    home.launcher_command = ["/py", "-m", "tgzr.edge.launcher"]
    assert json.loads(hm.subprocess_env()["TGZR_LAUNCHER"]) == ["/py", "-m", "tgzr.edge.launcher"]
    monkeypatch.setenv("TGZR_LAUNCHER", "/opt/tgzr-launcher")
    assert hm.launcher_command() == ["/opt/tgzr-launcher"]


def test_report_ready_and_env_file(home):
    home.add_org(ORG)
    hm = HomeManager(home.path, ORG, "tgzr.edge.nice_client")
    assert hm.env_file is None
    (home.path / ".env").write_text("A=1")
    assert hm.env_file == home.path / ".env"
    info = hm.report_ready()
    assert info.pid == os.getpid() and info.n is None
    assert hm.client.read_instance() == info
    assert hm.running_venv_number() is None or sys.prefix.startswith(str(hm.client.path))


def test_parse_launcher_command():
    assert parse_launcher_command('["py", "-m", "x"]') == ["py", "-m", "x"]
    assert parse_launcher_command("/bin/tgzr") == ["/bin/tgzr"]
    for bad in ("", "[]", "[1]", "[broken"):
        with pytest.raises(ValueError):
            parse_launcher_command(bad)


def test_spawn_detached_and_wait_pid(tmp_path):
    from tgzr.edge.home_manager import pid_alive, spawn_detached, wait_pid

    # Its own session on POSIX; Windows has no sessions (a new process group instead).
    own_session = "os.getsid(0) == os.getpid()" if os.name != "nt" else "True"
    proc = spawn_detached(
        [sys.executable, "-c", f"import os, sys; print(os.environ['X_TEST'], {own_session})"],
        log_path=tmp_path / "logs" / "child.log",
        env={"X_TEST": "hello"},
    )
    assert wait_pid(proc.pid, timeout=10)
    assert not pid_alive(proc.pid)
    assert (tmp_path / "logs" / "child.log").read_text().split() == ["hello", "True"]  # its own session
    assert pid_alive(os.getpid())


@pytest.mark.skipif(os.name == "nt", reason="Windows has no SIGTERM to ignore: terminate() is already a kill")
def test_stop_process_terms_then_kills(tmp_path):
    import subprocess
    import threading
    import time

    from tgzr.edge.home_manager import pid_alive, stop_process

    polite = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    threading.Thread(target=polite.wait, daemon=True).start()
    assert stop_process(polite.pid, timeout=10)
    assert not pid_alive(polite.pid)

    stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ok', flush=True); time.sleep(60)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    stubborn.stdout.readline()  # SIGTERM is ignored from now on
    threading.Thread(target=stubborn.wait, daemon=True).start()
    t = time.monotonic()
    assert stop_process(stubborn.pid, timeout=0.5)
    assert time.monotonic() - t >= 0.5 and not pid_alive(stubborn.pid)
    assert stop_process(stubborn.pid)  # already gone


def test_chain_stop_without_a_client(chain):
    from tgzr.edge.home_manager import NoSuchProcess

    assert chain.stop() is False
    with chain.instance_lock(), pytest.raises(NoSuchProcess, match="starting"):
        chain.stop()  # running, but no ready signal: the pid is unknown


# -- last launch, removal, org info -------------------------------------------------


def test_last_launch(home, chain):
    assert home.last_launch is None
    home.last_launch = LastLaunch(ORG, chain.slug)
    assert home.last_launch is None  # the chain has no spec yet
    chain.save_spec(ClientSpec("tgzr.edge.nice_client"))
    assert home.last_launch == LastLaunch(ORG, "tgzr.edge.nice_client")
    assert home.launcher_command is None  # the other keys are kept
    home.launcher_command = ["/py"]
    assert home.last_launch == LastLaunch(ORG, "tgzr.edge.nice_client")
    home.last_launch = None
    assert home.last_launch is None


def test_remove_client(home, chain):
    chain.save_spec(ClientSpec("tgzr.edge.nice_client"))
    _fake_venv(chain, "1")
    other = chain.org.client("other")
    other.save_spec(ClientSpec("other"))
    home.last_launch = LastLaunch(ORG, chain.slug)
    held = chain.instance_lock()
    with pytest.raises(AlreadyRunning):
        chain.org.remove_client(chain.slug)
    held.release()
    with chain.launch_lock(), pytest.raises(LaunchInProgress):
        chain.org.remove_client(chain.slug)
    assert chain.spec is not None and not chain.is_running()  # nothing deleted, no lock left held
    chain.org.remove_client(chain.slug)
    assert not chain.path.exists() and home.last_launch is None
    assert [c.slug for c in chain.org.clients()] == ["other"]
    chain.org.remove_client("never-there")


def test_remove_org(home, chain):
    chain.save_spec(ClientSpec("tgzr.edge.nice_client"))
    (chain.org.etc / "plugin.toml").write_text("")
    kept = home.add_org("https://other.example.com")
    home.last_launch = LastLaunch(ORG, chain.slug)
    held = chain.instance_lock()
    with pytest.raises(AlreadyRunning):
        home.remove_org(ORG)
    held.release()
    assert home.has_org(ORG) and (chain.org.etc / "plugin.toml").is_file()
    home.remove_org(ORG)
    assert not home.has_org(ORG) and not chain.org.path.exists() and home.last_launch is None
    assert [o.url for o in home.orgs()] == [kept.url]
    with pytest.raises(UnknownOrg):
        home.remove_org(ORG)


def test_fetch_org_info(monkeypatch):
    import io
    import urllib.request

    answers = {
        "https://org.example.com/info": b'{"organization": "Acme", "version": "0.200", "auth": {}}',
        "https://web.example.com/info": b'{"hello": 1}',
    }

    def urlopen(url, timeout):
        if url not in answers:
            raise OSError("no route")
        return io.BytesIO(answers[url])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    info = fetch_org_info(ORG + "/")
    assert (info.url, info.name, info.version) == (ORG, "Acme", "0.200")
    with pytest.raises(OrgUnreachable, match="not a tgzr org"):
        fetch_org_info("https://web.example.com")
    with pytest.raises(OrgUnreachable, match="not a reachable"):
        fetch_org_info("https://down.example.com")


def test_org_named(home):
    with pytest.raises(UnknownOrg, match=r"no org named 'Acme' .*\(known: none\)"):
        home.org_named("Acme")
    home.add_org(ORG, "Acme")
    home.add_org("https://studio.example.com", "Studio")
    assert home.org_named("Acme").url == ORG
    assert home.org_named("  acme ").url == ORG  # case and surrounding spaces are ignored
    with pytest.raises(UnknownOrg, match=r"\(known: Acme, Studio\)"):
        home.org_named("Nope")
    home.add_org("https://acme.example.org", "ACME")
    with pytest.raises(AmbiguousOrg, match="https://acme.example.org"):
        home.org_named("acme")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="zombies are read from /proc")
def test_a_zombie_of_another_parent_is_not_alive(tmp_path):
    """A client started by a launcher that stays open, then exited: the
    launcher has not collected it, and a third process asks."""
    import subprocess

    from tgzr.edge.home_manager import wait_pid

    # the parent starts a child that exits at once, prints its pid and never collects it
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess, sys, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'pass'])\n"
            "print(c.pid, flush=True)\n"
            "time.sleep(30)\n",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        pid = int(parent.stdout.readline())
        assert wait_pid(pid, timeout=10)
    finally:
        parent.kill()
        parent.wait()


def test_locked_packages_tell_versions_and_sources(tmp_path):
    """An editable project with a dynamic version has no version in the lock:
    it is still listed, with its source."""
    from tgzr.edge.home_manager import locked_packages
    from tgzr.libs.package_management import UVProject

    project = UVProject(tmp_path / "chain" / "3")
    assert locked_packages(project) == {}
    project.path.mkdir(parents=True)
    project.lock_path.write_text(
        "version = 1\n"
        '[[package]]\nname = "chain-venv"\nversion = "0"\nsource = { virtual = "." }\n'
        '[[package]]\nname = "From.Index"\nversion = "1.2"\nsource = { registry = "https://idx.test/simple" }\n'
        '[[package]]\nname = "dyn-app"\nsource = { editable = "../../src/dyn" }\n'
        '[[package]]\nname = "static-app"\nversion = "0.3"\nsource = { editable = "/abs/static" }\n'
    )
    assert locked_packages(project) == {
        "from-index": "1.2",
        "dyn-app": f"(editable: {tmp_path / 'src' / 'dyn'})",
        "static-app": f"0.3 (editable: {os.path.normpath(project.path / '/abs/static')})",  # drive-rooted on Windows
    }
