"""Module changes from a running org (D47): request command, reaction hand-over,
supervisor, recorded outcome, API."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

import pytest
from org_conftest import bearer, member_token, post_path
from tgzr.orgs.org.auth import system_principal
from tgzr.orgs.org.builtin import module_changes
from tgzr.orgs.org.builtin.module_changes import ModuleChange, record_results
from tgzr.orgs.org.module_ops import SUPERVISOR_ENV, ModuleOp, ModuleOps, OpResult, split_requirements
from tgzr.orgs.org.modules import CommandRejected
from tgzr.orgs.org.modules.loader import LoadedModule
from tgzr.orgs.org.supervisor import Supervisor

ADMIN = system_principal("test")
INDEX = "https://pkgs.example/simple"


# The supervisor's wake-up: SIGUSR1 on POSIX; Windows has none (D47), its value is only a token here.
WAKE = getattr(signal, "SIGUSR1", 10)


@pytest.fixture
def supervised(monkeypatch):
    """Pretend the org runs under a supervisor; collect the SIGUSR1s it would get."""
    signals: list[int] = []
    monkeypatch.setenv(SUPERVISOR_ENV, "4242")
    monkeypatch.setattr(module_changes, "notify_supervisor", lambda: signals.append(WAKE))
    return signals


def _from_registry(org, namespace: str, dist: str) -> None:
    lm = org.registry.modules[namespace]
    org.registry.modules[namespace] = LoadedModule(lm.module, dist, f"registry:{INDEX}")


def _request(org, **payload):
    return org.commands.execute(ADMIN, ModuleChange.TOPIC, "request", payload)


def _ops(org) -> ModuleOps:
    return ModuleOps(org.settings.project_dir)


# -- request ---------------------------------------------------------------------------


def test_request_needs_a_supervisor(org, monkeypatch):
    monkeypatch.delenv(SUPERVISOR_ENV, raising=False)
    with pytest.raises(CommandRejected, match="supervisor"):
        _request(org, op="install", requirement="acme.notes")


def test_request_needs_org_modules_admin(org, issuer, supervised):
    member = org.authenticator.authenticate(member_token(org, issuer, "m", "member"))
    with pytest.raises(Exception, match="org:modules:admin"):
        org.commands.execute(member, ModuleChange.TOPIC, "request", {"op": "install", "requirement": "x"})


def test_install_is_handed_to_the_supervisor_once(org, supervised):
    r = _request(org, op="install", requirement="acme.notes>=1.0", index=None)
    org.catch_up()  # the apply_change reaction
    pending = _ops(org).pending()
    assert pending is not None and pending.id == r.aggregate_id
    assert (pending.op, pending.requirement, pending.actor) == ("install", "acme.notes>=1.0", ADMIN.actor)
    assert supervised == [WAKE]
    # One change at a time.
    with pytest.raises(CommandRejected, match="in progress"):
        _request(org, op="install", requirement="other")


def test_several_modules_are_one_change(org, supervised):
    r = _request(org, op="install", requirement="acme.notes>=1.0,<2, acme.tickets[x, y]  acme.wiki")
    org.catch_up()
    op = _ops(org).pending()
    assert op.id == r.aggregate_id and supervised == [WAKE]
    assert split_requirements(op.requirement) == ["acme.notes>=1.0,<2", "acme.tickets[x, y]", "acme.wiki"]
    assert op.describe() == "install acme.notes>=1.0,<2, acme.tickets[x, y], acme.wiki"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", []),
        (" , \n ", []),
        ("a", ["a"]),
        ("a b,c\nd", ["a", "b", "c", "d"]),
        ("a, a", ["a"]),
        ("a >= 1.2, < 2 b == 1.*", ["a >= 1.2, < 2", "b == 1.*"]),
        ("a>=1 b ~=2.0", ["a>=1", "b ~=2.0"]),
        ("a>=1; python_version < '3.13'\nb", ["a>=1; python_version < '3.13'", "b"]),
        ("../acme tickets", ["../acme tickets"]),  # a path is a whole line
        ("a @ https://x.example/a.whl", ["a @ https://x.example/a.whl"]),
        ("not a requirement !", ["not a requirement !"]),  # refused by the caller, whole
    ],
)
def test_split_requirements(text, expected):
    assert split_requirements(text) == expected


def test_the_supervisor_installs_several_modules_at_once(tmp_path, monkeypatch):
    from tgzr.orgs.org import installer, module_ops
    from tgzr.orgs.org.settings import OrgSettings

    calls = []

    def install(settings, requirements, **kw):
        calls.append(requirements)
        return installer.InstallReport()

    monkeypatch.setattr(installer, "install", install)
    settings = OrgSettings(name="Acme", project_dir=tmp_path)
    assert module_ops.apply(settings, ModuleOp("i1", "install", requirement="acme.notes\nacme.wiki>=1,<2")).ok
    assert calls == [["acme.notes", "acme.wiki>=1,<2"]]


def test_open_request_blocks_even_before_the_reaction_ran(org, supervised):
    _request(org, op="install", requirement="acme.notes")
    with pytest.raises(CommandRejected, match="in progress"):
        _request(org, op="install", requirement="other")


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"op": "install", "requirement": ""}, "needs a requirement"),
        ({"op": "install", "requirement": "not a requirement !"}, "invalid requirement"),
        ({"op": "install", "requirement": "acme.notes\nnot a requirement !"}, "invalid requirement"),
        ({"op": "install", "requirement": "acme.notes", "index": "https://evil.example/simple"}, "trusted"),
        ({"op": "upgrade", "namespace": "nope"}, "not installed"),
        ({"op": "uninstall", "namespace": "org"}, "built in"),
        ({"op": "uninstall", "namespace": "tasks"}, "built in"),  # passed in explicitly, no package
    ],
)
def test_invalid_requests(org, supervised, payload, match):
    with pytest.raises(CommandRejected, match=match):
        _request(org, **payload)


def test_paths_need_allow_local_modules(org, supervised, tmp_path):
    org.settings.allow_local_modules = False
    with pytest.raises(CommandRejected, match="allow_local_modules"):
        _request(org, op="install", requirement=str(tmp_path))
    org.settings.allow_local_modules = True
    with pytest.raises(CommandRejected, match="separately"):
        _request(org, op="install", requirement=f"{tmp_path}\nacme.notes")
    _request(org, op="install", requirement=str(tmp_path))


def test_already_installed_is_an_upgrade(org, supervised):
    _from_registry(org, "tasks", "tgzr.orgs.modules.tasks")
    with pytest.raises(CommandRejected, match="upgrade it instead"):
        _request(org, op="install", requirement="tgzr-orgs-modules-tasks>=2")
    with pytest.raises(CommandRejected, match="modules-tasks is already installed"):  # none is installed
        _request(org, op="install", requirement="acme.notes tgzr-orgs-modules-tasks")


def test_upgrade_pins_the_version_and_its_index(org, supervised):
    _from_registry(org, "tasks", "tgzr.orgs.modules.tasks")
    _request(org, op="upgrade", namespace="tasks", version="2.0.1")
    org.catch_up()
    op = _ops(org).pending()
    assert (op.op, op.requirement, op.index, op.distribution) == (
        "upgrade",
        "tgzr.orgs.modules.tasks==2.0.1",
        INDEX,
        "tgzr.orgs.modules.tasks",
    )


def test_uninstall_refused_while_another_module_requires_it(org, supervised):
    _from_registry(org, "directory", "tgzr.orgs.modules.directory")
    if "directory" not in org.registry.modules["tasks"].module.requires:
        pytest.skip("tasks does not require directory")
    with pytest.raises(CommandRejected, match="required by tasks"):
        _request(org, op="uninstall", namespace="directory")


def test_uninstall(org, supervised):
    _from_registry(org, "tasks", "tgzr.orgs.modules.tasks")
    _request(org, op="uninstall", namespace="tasks")
    org.catch_up()
    op = _ops(org).pending()
    assert (op.op, op.namespace, op.distribution) == ("uninstall", "tasks", "tgzr.orgs.modules.tasks")


def test_pin_needs_a_module_off_its_publishers_main_index(org, supervised, monkeypatch):
    """Pin: a module locked from an index its publisher also allows, not its main one."""
    with pytest.raises(CommandRejected, match="nothing to pin"):
        _request(org, op="pin")
    lm = org.registry.modules["tasks"]
    monkeypatch.setattr(org.settings, "trusted_publishers", {lm.module.publisher: ["https://main.example", INDEX]})
    _from_registry(org, "tasks", "tgzr.orgs.modules.tasks")  # locked from INDEX: allowed, not the main one
    _request(org, op="pin")
    org.catch_up()
    op = _ops(org).pending()
    assert op.op == "pin" and op.describe() == "pin the modules to their publishers' main indexes"


def test_the_supervisor_applies_a_pin(tmp_path, monkeypatch):
    from tgzr.orgs.org import installer, module_ops
    from tgzr.orgs.org.installer import InstallReport
    from tgzr.orgs.org.settings import OrgSettings

    monkeypatch.setattr(installer, "pin", lambda settings: InstallReport(log=["pinned x to main (was other)"]))
    result = module_ops.apply(OrgSettings(name="Acme", project_dir=tmp_path), ModuleOp("p1", "pin", actor="alice"))
    assert result.ok and result.log == ["pinned x to main (was other)"]


# -- after the restart --------------------------------------------------------------------


def _finish(org, ok=True, error=None) -> str:
    """What the supervisor does: record a result for the pending request, clear it."""
    ops = _ops(org)
    op = ops.pending()
    ops.append_result(OpResult(op.id, ok, asdict(op), log=["done"], error=error))
    ops.clear_request(op.id)
    return op.id


def test_outcome_is_recorded_once_and_the_reaction_does_not_reapply(org, supervised):
    r = _request(org, op="install", requirement="acme.notes")
    org.catch_up()
    change_id = _finish(org, ok=False, error="resolution failed")
    assert record_results(org) == 1
    assert record_results(org) == 0
    assert org.store.load(ModuleChange, change_id).status == "failed"
    # A replayed reaction (crash before its position was saved) does nothing.
    supervised.clear()
    module_changes.apply_change(
        type("Ctx", (), {"module": org.commands.module_context("org")})(),
        next(e for e in org.store.read(after=0, limit=1000) if e.event_type == ModuleChange.Requested.TOPIC),
    )
    assert _ops(org).pending() is None and supervised == []
    assert r.aggregate_id == change_id
    # A new change may be requested now.
    _request(org, op="install", requirement="acme.other")


def test_only_the_org_records_outcomes(org, supervised):
    r = _request(org, op="install", requirement="acme.notes")
    with pytest.raises(CommandRejected, match="only the org"):
        org.commands.execute(ADMIN, ModuleChange.TOPIC, "complete", {"ok": True}, r.aggregate_id)


def test_start_records_outcomes(org, supervised):
    _request(org, op="install", requirement="acme.notes")
    org.catch_up()
    change_id = _finish(org)
    org.start()
    try:
        assert org.store.load(ModuleChange, change_id).status == "done"
    finally:
        org.stop()


# -- API -------------------------------------------------------------------------------------


def test_changes_endpoint(org, client, issuer, supervised):
    admin_h = bearer(member_token(org, issuer, "a", "admin"))
    r = post_path(
        client,
        "/aggregates/org.ModuleChange/commands/request",
        json={"op": "install", "requirement": "acme.notes"},
        headers=admin_h,
    )
    assert r.status_code == 200, r.text
    org.catch_up()
    body = client.get("/admin/modules/changes", headers=admin_h).json()
    assert body["supervised"] is True
    assert body["pending"]["requirement"] == "acme.notes"
    assert body["history"] == []
    _finish(org)
    body = client.get("/admin/modules/changes", headers=admin_h).json()
    assert body["pending"] is None and body["history"][0]["ok"] is True
    member = bearer(member_token(org, issuer, "m", "member"))
    assert client.get("/admin/modules/changes", headers=member).status_code == 403
    assert client.get("/admin/modules/updates", headers=member).status_code == 403


def test_updates_endpoint_without_network(client, issuer, org):
    rows = client.get("/admin/modules/updates", headers=bearer(member_token(org, issuer, "a", "admin"))).json()
    by_ns = {r["namespace"]: r for r in rows}
    assert by_ns["org"]["error"] == "built in" and by_ns["org"]["update_available"] is False


# -- supervisor --------------------------------------------------------------------------------

CHILD = (
    "import os, signal, sys, time\n"
    "open(sys.argv[1], 'a').write(os.environ['" + SUPERVISOR_ENV + "'] + '\\n')\n"
    "signal.signal(signal.SIGTERM, lambda *a: sys.exit(int(sys.argv[2])))\n"
    "time.sleep(60)\n"
)


def _child(tmp_path: Path, code: int = 0) -> list[str]:
    return [sys.executable, "-c", CHILD, str(tmp_path / "starts"), str(code)]


def _starts(tmp_path: Path) -> list[str]:
    p = tmp_path / "starts"
    return p.read_text().split() if p.exists() else []


def _wait(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.05)
    assert check()


def _fake_apply(applied: list[ModuleOp]):
    def apply(op: ModuleOp) -> OpResult:
        applied.append(op)
        return OpResult(op.id, True, asdict(op), log=["installed"])

    return apply


def test_supervisor_applies_a_change_between_two_runs(tmp_path):
    applied: list[ModuleOp] = []
    sup = Supervisor(_child(tmp_path, 7), tmp_path, _fake_apply(applied), stop_timeout=5)
    result: list[int] = []
    t = threading.Thread(target=lambda: result.append(sup.run()))
    t.start()
    try:
        _wait(lambda: len(_starts(tmp_path)) == 1)
        assert _starts(tmp_path) == [str(os.getpid())]  # the child knows its supervisor
        assert ModuleOps(tmp_path).submit(ModuleOp(id="c1", op="install", requirement="acme.notes"))
        sup._on_change(WAKE, None)
        _wait(lambda: len(_starts(tmp_path)) == 2)
        assert [op.id for op in applied] == ["c1"]
        ops = ModuleOps(tmp_path)
        assert ops.pending() is None and ops.history()[0].id == "c1"
        # A spurious signal (nothing pending) does not restart the org.
        sup._on_change(WAKE, None)
        time.sleep(0.5)
        assert len(_starts(tmp_path)) == 2
    finally:
        sup._on_stop(signal.SIGTERM, None)
        t.join(10)
    if os.name != "nt":  # Windows stops the child with CTRL_BREAK: its own exit status
        assert result == [7]  # the child's exit code


@pytest.mark.skipif(os.name == "nt", reason="POSIX: a process killed by a signal; Windows reports an exit code")
def test_supervisor_reports_a_signal_death(tmp_path):
    """uvicorn re-raises SIGTERM after a graceful shutdown: the child dies of it."""
    child = [sys.executable, "-c", "import os, signal, time; time.sleep(0.3); os.kill(os.getpid(), signal.SIGTERM)"]
    assert Supervisor(child, tmp_path, _fake_apply([])).run() == -signal.SIGTERM


def test_a_killed_org_ends_the_supervisor_with_137_not_a_traceback(tmp_path, monkeypatch):
    """After stop_timeout the org is killed (SIGKILL): that signal cannot be re-raised."""
    from tgzr.orgs.org import supervisor as mod

    if mod.WINDOWS:
        pytest.skip("POSIX signals")
    monkeypatch.setattr(mod.Supervisor, "install_signal_handlers", lambda self: None)
    monkeypatch.setattr(mod.Supervisor, "run", lambda self: -signal.SIGKILL)
    assert mod.run_supervised([sys.executable, "-c", "pass"], tmp_path, _fake_apply([])) == 128 + signal.SIGKILL


def test_supervisor_polls_for_requests_without_sigusr1(tmp_path):
    """Windows fallback: no signal arrives, the request file alone triggers the change."""
    applied: list[ModuleOp] = []
    sup = Supervisor(_child(tmp_path), tmp_path, _fake_apply(applied), stop_timeout=5, poll_requests=True)
    t = threading.Thread(target=sup.run)
    t.start()
    try:
        _wait(lambda: len(_starts(tmp_path)) == 1)
        ModuleOps(tmp_path).submit(ModuleOp(id="p1", op="install", requirement="acme.notes"))
        _wait(lambda: len(_starts(tmp_path)) == 2)
        assert [op.id for op in applied] == ["p1"]
        assert ModuleOps(tmp_path).pending() is None
    finally:
        sup._on_stop(signal.SIGTERM, None)
        t.join(10)


def test_notify_without_sigusr1_sends_nothing(monkeypatch):
    from tgzr.orgs.org import module_ops

    sent: list = []
    monkeypatch.setenv(SUPERVISOR_ENV, "4242")
    monkeypatch.delattr(signal, "SIGUSR1", raising=False)  # absent on Windows already
    monkeypatch.setattr(module_ops.os, "kill", lambda *a: sent.append(a))
    module_ops.notify_supervisor()
    assert sent == []


def test_run_warns_on_windows(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from tgzr.orgs.org import cli

    monkeypatch.setattr("tgzr.orgs.org.supervisor.run_supervised", lambda *a: 0)
    monkeypatch.chdir(tmp_path)
    for windows in (True, False):
        monkeypatch.setattr(cli, "IS_WINDOWS", windows)
        res = CliRunner().invoke(cli.main, ["--project-dir", str(tmp_path), "run"])
        assert res.exit_code == 0, res.output
        assert ("not production ready" in res.output) is windows
    res = CliRunner().invoke(cli.main, ["run", "--help"])
    assert "not production ready" not in res.output


def test_supervisor_applies_a_leftover_request_before_starting(tmp_path):
    ops = ModuleOps(tmp_path)
    ops.submit(ModuleOp(id="left", op="uninstall", namespace="notes", distribution="acme.notes"))
    applied: list[ModuleOp] = []
    sup = Supervisor(_child(tmp_path), tmp_path, _fake_apply(applied), stop_timeout=5)
    t = threading.Thread(target=sup.run)
    t.start()
    try:
        _wait(lambda: len(_starts(tmp_path)) == 1)
        assert [op.id for op in applied] == ["left"]
    finally:
        sup._on_stop(signal.SIGTERM, None)
        t.join(10)
    # Already applied: submitting it again is a no-op.
    assert ops.submit(ModuleOp(id="left", op="uninstall")) is False


def test_supervisor_returns_when_the_org_exits(tmp_path):
    sup = Supervisor([sys.executable, "-c", "raise SystemExit(3)"], tmp_path, _fake_apply([]))
    assert sup.run() == 3


def test_run_cli_supervises_serve(tmp_path, monkeypatch):
    """'run' starts 'python -m tgzr.orgs.org serve' with the supervisor's pid."""
    calls = {}

    def fake(argv, project_dir, apply):
        calls.update(argv=argv, project_dir=project_dir)
        return 0

    monkeypatch.setattr("tgzr.orgs.org.supervisor.run_supervised", fake)
    monkeypatch.chdir(tmp_path)  # 'main' chdirs to --project-dir: restore it afterwards
    from click.testing import CliRunner
    from tgzr.orgs.org.cli import main

    res = CliRunner().invoke(main, ["--project-dir", str(tmp_path), "-v", "run", "--port", "9000"])
    assert res.exit_code == 0, res.output
    assert calls["argv"][1:] == ["-m", "tgzr.orgs.org", "-v", "serve", "--port", "9000"]
    assert calls["project_dir"] == tmp_path.resolve()


def test_python_m_entry_point():
    out = subprocess.run(
        [sys.executable, "-m", "tgzr.orgs.org", "serve", "--help"], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0 and "Serve the org in this process" in out.stdout
