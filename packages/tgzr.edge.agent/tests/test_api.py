"""The local API behind the guard, the command line, and the running agent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient
from tgzr.edge.agent import AgentClient, AgentError, BrokerTokenSource, cli
from tgzr.edge.agent.server import build_server, instance, serve
from tgzr.libs.localserver import Principal, user_secret

H = "d4" + "2" * 62
USER = "user-secret-for-tests"


@pytest.fixture
def api(agent):
    server, _ = build_server(agent.home, agent=agent, port=45999, secret=USER)
    http = TestClient(server.config.app, base_url="http://127.0.0.1:45999")
    return AgentClient("http://127.0.0.1:45999", USER, http=http), http


def test_the_api_needs_a_secret(api):
    client, http = api
    assert http.get("/environments").status_code == 403
    assert http.get("/environments", headers={"authorization": "Bearer wrong"}).status_code == 403
    from tgzr.edge.agent._version import __version__

    health = http.get("/health").json()
    assert health["ok"] is True and health["version"] == __version__
    assert health["versions"]["tgzr.edge.agent"] == __version__ and health["python"].count(".") == 2
    assert client.health()["version"] == __version__
    assert http.get("/environments", headers={"host": "evil:1", "authorization": f"Bearer {USER}"}).status_code == 403


def test_ensure_streams_progress_then_lists(api, fake_org, builder):
    client, _ = api
    fake_org.add_context("e", H)
    messages: list[str] = []
    result = client.ensure({"org": fake_org.url, "context": {"entity_id": "e"}}, messages.append)
    assert result["status"] == "ready" and result["hash"] == H and result["spec_hash"] == "spec-" + H
    assert any("fake build" in m for m in messages) and any(m.startswith("ready in") for m in messages)
    by_hash = client.ensure({"org": fake_org.url, "lock_hash": H})  # plain JSON
    assert by_hash["status"] == "ready" and builder.builds == [H]
    [row] = client.environments()
    assert row["hash"] == H and row["kind"] == "venv" and row["pinned"] is False and row["in_use"] is False
    client.pin(H)
    assert client.environments()[0]["pinned"] is True
    client.pin(H, False)
    assert client.gc(budget_gb=0, dry_run=True)["removed"] == []  # recent


def test_ensure_errors_are_sentences(api, fake_org, builder):
    client, _ = api
    fake_org.add_context("e", H)
    builder.fail = "No solution found when resolving"
    with pytest.raises(AgentError, match="It does not work with what is already installed.") as e:
        client.ensure({"org": fake_org.url, "context": {"entity_id": "e"}}, lambda _m: None)
    assert e.value.payload["log"].endswith("build.log")
    with pytest.raises(AgentError) as e:
        client.ensure({"org": fake_org.url, "lock_hash": H})
    assert e.value.status == 422
    with pytest.raises(AgentError) as e:
        client.ensure({"org": fake_org.url})
    assert e.value.status == 400


def test_tokens_for_the_command_line_and_for_spawned_processes(api, agent, fake_org):
    client, http = api
    assert client.token(fake_org.url) == "tok"
    child = agent.secrets.add(Principal("process", "p", {"org": fake_org.url}))
    assert BrokerTokenSource(AgentClient(client.url, child, http=http), fake_org.url).access_token() == "tok"
    with pytest.raises(AgentError) as e:
        AgentClient(client.url, child, http=http).token("https://other-org.example")
    assert e.value.status == 403
    with pytest.raises(AgentError) as e:  # a spawned process cannot pin, sign in, or get a run plan
        AgentClient(client.url, child, http=http).pin(H)
    assert e.value.status == 403
    source = BrokerTokenSource(AgentClient(client.url, child, http=http), fake_org.url)
    source.access_token()
    source.invalidate()
    assert source.access_token() == "access-1" and fake_org.refreshes == 1


def test_run_and_processes(api, fake_org, tmp_path):
    client, _ = api
    fake_org.add_context("e", H)
    out = tmp_path / "out.txt"
    code = f"import os; open({str(out)!r}, 'w').write(os.environ['TGZR_CONTEXT'])"
    record = client.run({"org": fake_org.url, "entity_id": "e", "argv": [sys.executable, "-c", code]})
    assert record["lock_hash"] == H and record["pid"]
    deadline = time.monotonic() + 30
    while not out.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert out.read_text() == "e"
    assert isinstance(client.processes(), list)


def test_managed_clients_list_and_settings(api):
    _, http = api
    auth = {"authorization": f"Bearer {USER}"}
    assert http.get("/clients", headers=auth).json() == {"clients": []}
    assert http.get("/clients/settings", headers=auth).json() == {
        "warm_clients": 3,
        "idle_minutes": 20,
        "warm_memory_mb": 1024,
    }
    # a client that cannot start (no UI environment, org unreachable) answers with the reason
    r = http.post("/clients/org/start", params={"org": "http://127.0.0.1:9"}, headers=auth)
    assert r.status_code == 500 and r.json()["error"]


def test_cli_run_and_envs(api, fake_org, tmp_path, monkeypatch, capsys):
    client, _ = api
    monkeypatch.setattr(cli, "_client", lambda home: client)
    fake_org.add_context("e", H)
    out = tmp_path / "cli.txt"
    code = f"import os; open({str(out)!r}, 'w').write(os.environ['TGZR_LOCK_HASH'])"
    home = ["--home-dir", str(tmp_path / "home")]
    assert cli.main([*home, "run", "--org", fake_org.url, "--context", "e", "--", sys.executable, "-c", code]) == 0
    assert out.read_text() == H
    assert "tgzr: fake build" in capsys.readouterr().err
    assert cli.main([*home, "envs", "list"]) == 0
    assert H[:16] in capsys.readouterr().out
    assert cli.main([*home, "envs", "pin", H]) == 0
    assert cli.main([*home, "envs", "gc", "--budget-gb", "0"]) == 0
    assert "removed 0 environment(s)" in capsys.readouterr().out
    assert cli.main([*home, "run", "--org", fake_org.url, "--context", "nope", "--", "x"]) == 1
    assert "refused" in capsys.readouterr().err


def test_shutdown_is_for_the_command_line_and_needs_a_server(api, agent, fake_org):
    client, http = api
    with pytest.raises(AgentError) as e:  # not started by serve(): nothing to stop
        client.shutdown()
    assert e.value.status == 409
    stopped = threading.Event()
    agent.stop_server = stopped.set
    child = agent.secrets.add(Principal("process", "p", {"org": fake_org.url, "client": "1"}))
    with pytest.raises(AgentError) as e:  # an org client or a spawned process may not stop the agent
        AgentClient(client.url, child, http=http).shutdown()
    assert e.value.status == 403 and not stopped.is_set()
    client.shutdown()
    assert stopped.wait(5)  # once the clients are stopped (none here)
    assert agent.clients.closing_payload(done=True) == {"orgs": [], "forced": False, "done": True}


def test_a_forced_shutdown_is_passed_to_the_clients(api, agent, monkeypatch):
    client, _http = api
    agent.stop_server = lambda: None
    calls = []
    monkeypatch.setattr(agent.clients, "close", lambda **kw: calls.append(kw))
    client.shutdown(force=True)
    assert calls and calls[0]["force"] is True


def test_shutdown_stops_a_served_agent(tmp_path, memory_keyring):
    home = tmp_path / "home"
    t = threading.Thread(target=serve, args=(home,), daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while instance(home) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    inst = instance(home)
    assert inst is not None
    AgentClient(inst.url, user_secret(create=False) or "").shutdown()
    t.join(15)
    assert not t.is_alive()
    assert not (home / "agent" / "instance.json").exists()


def test_a_served_agents_unexpected_errors_go_to_its_log(tmp_path, memory_keyring, monkeypatch):
    """A spawned agent's stderr goes nowhere: the traceback behind a 500 is in agent.log."""
    from tgzr.edge.agent.clients import ClientManager
    from tgzr.edge.agent.server import agent_log_file

    def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("boom from the start")

    monkeypatch.setattr(ClientManager, "start", boom)
    home = tmp_path / "home"
    t = threading.Thread(target=serve, args=(home,), daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while instance(home) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    inst = instance(home)
    assert inst is not None
    client = AgentClient(inst.url, user_secret(create=False) or "")
    with pytest.raises(AgentError, match="RuntimeError: boom from the start"):
        client.start_client("https://org.example")
    client.shutdown()
    t.join(15)
    text = agent_log_file(home).read_text()
    assert "Traceback" in text and "RuntimeError: boom from the start" in text


def test_ensure_running_waits_for_a_stopping_agent(tmp_path, monkeypatch):
    """After the desktop's Quit, the old agent holds its lock while its clients stop:
    the agent started meanwhile exits (AlreadyRunning) and is started again."""
    from tgzr.edge.agent import server

    home = tmp_path / "home"
    (home / "agent").mkdir(parents=True)
    held = home / "held"
    hold = (  # the old agent: holds the lock for a moment, then ends
        "import sys, time; from pathlib import Path; from filelock import FileLock; "
        f"lock = FileLock({str(home / 'agent' / 'agent.lock')!r}); lock.acquire(); "
        f"Path({str(held)!r}).touch(); time.sleep(1); lock.release()"
    )
    old_agent = subprocess.Popen([sys.executable, "-c", hold])
    deadline = time.monotonic() + 10
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    spawned = []

    class Proc:
        def __init__(self, holds_lock):
            self.holds_lock = holds_lock

        def poll(self):
            return None if self.holds_lock else 3

    def spawn(h):
        got = server._lock_free(h)
        spawned.append(got)
        if got:
            server.write_json(server.instance_file(h), {"port": 1, "pid": os.getpid()})
        return Proc(got)

    monkeypatch.setattr(server, "_spawn", spawn)
    monkeypatch.setattr(server, "_healthy", lambda inst: inst.port == 1)
    told: list[str] = []
    assert server.ensure_running(home, timeout=5, on_wait=told.append).port == 1
    assert spawned[0] is False and spawned[-1] is True
    assert told == [server.WAITING_FOR_STOPPING_AGENT]  # said once, however long the wait
    old_agent.wait(10)


def test_the_agent_writes_only_port_and_pid(tmp_path, memory_keyring):
    home = tmp_path / "home"
    servers = []
    t = threading.Thread(target=serve, args=(home,), kwargs={"on_server": servers.append}, daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while instance(home) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    inst = instance(home)
    assert inst is not None
    data = json.loads((home / "agent" / "instance.json").read_text())
    assert set(data) == {"port", "pid"}
    secret = user_secret(create=False)
    assert secret and secret not in (home / "agent" / "instance.json").read_text()
    r = httpx.get(inst.url + "/environments", headers={"authorization": f"Bearer {secret}"})
    assert r.status_code == 200 and r.json() == {"environments": []}
    from tgzr.edge.agent.server import AlreadyRunning

    with pytest.raises(AlreadyRunning):
        serve(home)
    servers[0].should_exit = True
    t.join(10)
    assert not (home / "agent" / "instance.json").exists()


def test_cli_run_starts_a_dcc_without_a_command(api, agent, fake_org, tmp_path, monkeypatch):
    """``tgzr run --profile dcc:<name> [-- files]``: the agent probes, builds and
    launches; argv are the files to open."""
    from dcc_fakes import FakeLauncher, use_launchers

    out = tmp_path / "dcc.txt"

    class Launching(FakeLauncher):
        def launch_argv(self, install, bootstrap, files, *, background=False):
            code = f"import os, sys; open({str(out)!r}, 'w').write(os.environ['TGZR_DCC_SITE'] + '|' + sys.argv[1])"
            return [sys.executable, "-c", code, *[str(f) for f in files]]

    exe = tmp_path / "fakedcc-5.3" / "fakedcc.exe"
    exe.parent.mkdir()
    exe.write_text("")
    use_launchers(agent, {"fakedcc": Launching({exe: "5.3.0"})})
    client, _ = api
    monkeypatch.setattr(cli, "_client", lambda home: client)
    fake_org.add_context("sh010", H, interpreter="~=5.3.0")
    home = ["--home-dir", str(tmp_path / "home")]
    args = [*home, "run", "--org", fake_org.url, "--context", "sh010", "--profile", "dcc:fakedcc", "--", "a.blend"]
    assert cli.main(args) == 0
    site, opened = out.read_text().split("|")
    assert site == str(agent.store.get(H).env_path) and opened == "a.blend"


def test_on_windows_the_agent_gets_a_hidden_console_its_children_share(tmp_path, monkeypatch):
    """Not DETACHED_PROCESS: then each console child (a client's python.exe, uv) opens a window."""
    from tgzr.edge.agent import server

    monkeypatch.setattr(server.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "DETACHED_PROCESS", 0x8, raising=False)
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "pythonw.exe").touch()
    (scripts / "python.exe").touch()
    monkeypatch.setattr(server.sys, "executable", str(scripts / "pythonw.exe"))  # the tgzr executable
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: seen.update(kw, argv=argv))
    server._spawn(tmp_path)
    assert seen["creationflags"] == 0x200 | 0x08000000
    assert "start_new_session" not in seen
    # pythonw.exe is a GUI program: Windows gives it no console, CREATE_NO_WINDOW or not
    assert seen["argv"][0] == str(scripts / "python.exe")


def test_console_python_keeps_any_other_interpreter(tmp_path):
    from pathlib import Path

    from tgzr.edge.agent.server import console_python

    assert console_python("/usr/bin/python3") == str(Path("/usr/bin/python3"))
    lonely = tmp_path / "pythonw.exe"  # no python.exe next to it: kept
    assert console_python(str(lonely)) == str(lonely)


def _service_package(root: Path) -> None:
    """An installed-looking distribution with a tgzr.edge.services entry point (V3-D48)."""
    (root / "svc_demo.py").write_text(
        "from abc import abstractmethod\n"
        "from tgzr.libs.services import Provide, Service, ServicePackage\n"
        "class Hello(Service):\n"
        "    @abstractmethod\n"
        "    def hello(self) -> str: ...\n"
        "class DemoHello(Hello):\n"
        "    def hello(self) -> str:\n"
        "        return 'hello from ' + self.provider.name\n"
        "package = ServicePackage('demo', provides=(Provide(Hello, DemoHello),))\n"
    )
    info = root / "svc_demo-0.1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: svc-demo\nVersion: 0.1\n")
    (info / "entry_points.txt").write_text("[tgzr.edge.services]\ndemo = svc_demo:package\n")


def test_cli_run_with_services_binds_the_service_packages(api, fake_org, tmp_path, monkeypatch):
    client, _ = api
    monkeypatch.setattr(cli, "_client", lambda home: client)
    fake_org.add_context("e", H)
    site = tmp_path / "site"
    site.mkdir()
    _service_package(site)
    monkeypatch.setenv("PYTHONPATH", str(site))
    out = tmp_path / "svc.txt"
    code = (
        "import svc_demo\n"
        "from tgzr.orgs.connect.script import current\n"
        "try:\n"
        "    current.service(svc_demo.Hello)\n"
        "except LookupError as e:\n"
        "    first = 'refused: ' + str(e)\n"
        "current.services_enabled = True\n"
        f"open({str(out)!r}, 'w').write(first + '|' + current.service(svc_demo.Hello).hello() + '|' + current.lock_hash)\n"
    )
    home = ["--home-dir", str(tmp_path / "home")]
    args = ["run", "--org", fake_org.url, "--context", "e"]
    assert cli.main([*home, *args, "--", sys.executable, "-c", code]) == 0
    first, hello, lock = out.read_text().split("|")
    assert "run it with --with-services" in first and hello == "hello from demo" and lock == H
    code_flag = (
        f"import svc_demo, os\nfrom tgzr.orgs.connect.script import current\n"
        f"open({str(out)!r}, 'w').write(os.environ['TGZR_SERVICES'] + current.service(svc_demo.Hello).hello())\n"
    )
    assert cli.main([*home, *args, "--with-services", "--", sys.executable, "-c", code_flag]) == 0
    assert out.read_text() == "1hello from demo"


def test_tgzr_reactors_supervise_needs_an_enrolled_host(tmp_path, memory_keyring, capsys):
    home = ["--home-dir", str(tmp_path / "home")]
    assert cli.main([*home, "reactors", "supervise", "--org", "https://org.test"]) == 1
    assert "not enrolled" in capsys.readouterr().err


def test_ctrl_c_stops_a_served_agent(tmp_path, memory_keyring):
    """`tgzr --headless` in a terminal: a SIGINT closes the clients (killed) and the agent."""
    import signal

    from tgzr.edge.agent import server as server_module

    home = tmp_path / "home"
    servers = []
    t = threading.Thread(target=serve, args=(home,), kwargs={"on_server": servers.append}, daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while instance(home) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert instance(home) is not None
    servers[0].handle_exit(signal.SIGINT, None)  # what uvicorn's signal handler calls
    t.join(15)
    assert not t.is_alive()
    assert not (home / "agent" / "instance.json").exists()
    assert server_module._lock_free(home)


def test_the_desktops_event_stream_ends_with_the_close(tmp_path, memory_keyring):
    """The desktop's open stream gets the last `closing` event, then ends: the agent's
    server does not wait for it (its 5 s graceful timeout)."""
    home = tmp_path / "home"
    t = threading.Thread(target=serve, args=(home,), daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while instance(home) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    inst = instance(home)
    assert inst is not None
    client = AgentClient(inst.url, user_secret(create=False) or "")
    seen: list[tuple[str, dict]] = []
    connected = threading.Event()

    def follow() -> None:
        for event in client.client_events():
            seen.append(event)
            connected.set()

    reader = threading.Thread(target=follow, daemon=True)
    reader.start()
    assert connected.wait(5)
    t0 = time.monotonic()
    client.shutdown()
    reader.join(5)
    t.join(5)
    assert not reader.is_alive() and not t.is_alive()
    assert time.monotonic() - t0 < 3
    assert seen[-1] == ("closing", {"orgs": [], "forced": False, "done": True})
