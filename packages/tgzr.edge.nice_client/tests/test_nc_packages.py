"""The user's packages: an overlay on the org's UI lock, built by the agent
(V3-D22), behind the unchanged ``PackageInstaller`` service the hub uses."""

from __future__ import annotations

import pytest
from nc_helpers import FakeAgent, client_runtime
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.installer import InstallError, PackageInstaller, PackageState, editable_source
from tgzr.edge.nice_client.ui_env import Phase


def installer_for(agent: FakeAgent | None, **kw):
    app = NiceApp("consumer")
    ref = app.require(PackageInstaller)
    rt = client_runtime("https://org.test", "tok", plugins=[app], agent=agent, lock_hash="L1", **kw)
    return ref.get(), rt


def test_install_asks_the_agent_for_an_overlay_and_keeps_the_list_in_a_document():
    agent = FakeAgent()
    agent.extra["/clients/overlay"] = lambda body: (200, {"lock_hash": "L2"})
    installer, rt = installer_for(agent)
    installer.install("acme.notes")
    assert agent.ops("/clients/overlay") == [{"org": "https://org.test", "packages": ["acme.notes"]}]
    assert installer.status("acme.notes").state is PackageState.INSTALL_PENDING
    assert installer.restart_needed and rt.ui_env.phase is Phase.BUILT  # type: ignore[union-attr]
    stored = rt.require_apps().documents.read(("manage", "packages"))
    assert stored is not None and stored.content == {"packages": ["acme.notes"]}
    installer.remove("acme.notes")
    assert agent.ops("/clients/overlay")[-1]["packages"] == []
    assert installer.status("acme.notes").state is PackageState.AVAILABLE


def test_an_agent_refusing_the_overlay_is_an_error():
    installer, rt = installer_for(FakeAgent())  # 404 on /clients/overlay
    with pytest.raises(InstallError):
        installer.install("acme.notes")
    assert rt.ui_env.user_packages() == []  # type: ignore[union-attr]


def test_a_failed_overlay_changes_nothing():
    agent = FakeAgent()
    agent.extra["/clients/overlay"] = lambda body: (400, {"error": "No solution found when resolving"})
    installer, rt = installer_for(agent)
    with pytest.raises(InstallError, match="does not work with what is already installed"):
        installer.install("acme.notes")
    assert rt.ui_env.user_packages() == []  # type: ignore[union-attr]


def test_url_requirements_are_refused():
    installer, _ = installer_for(FakeAgent())
    with pytest.raises(InstallError, match="URL"):
        installer.install("acme @ https://evil.test/acme.whl")


def test_load_indexes_asks_the_org_once_when_signed_in(monkeypatch):
    from tgzr.edge.nice_client.ui_env import UiStatus

    installer, rt = installer_for(None)
    env = rt.ui_env
    assert env is not None and installer.indexes() == ()
    calls = []

    def check() -> UiStatus:
        calls.append(1)
        env.status = UiStatus(running="L1", indexes=["https://pi.test/acme/beta"])
        return env.status

    monkeypatch.setattr(env, "check", check)
    assert installer.load_indexes() == ""
    assert installer.indexes() == ("https://pi.test/acme/beta",)
    assert installer.load_indexes() == "" and calls == [1]  # known: not asked again


def test_load_indexes_says_why_there_are_none(monkeypatch):
    signed_out = NiceApp("consumer")
    ref = signed_out.require(PackageInstaller)
    client_runtime("https://org.test", None, plugins=[signed_out])  # no session
    assert ref.get().load_indexes() == "Sign in to your organization to see its apps."

    installer, rt = installer_for(None)

    def check():
        raise RuntimeError("org down")

    monkeypatch.setattr(rt.ui_env, "check", check)
    assert installer.load_indexes() == "Your organization could not be asked for its apps: org down"
    assert installer.indexes() == ()


def test_the_agents_pending_environment_offers_a_restart(monkeypatch):
    """A new TGZR executable built a newer client for this org: the client is told,
    though the org's lock for its own version is the one it runs."""
    agent = FakeAgent()
    agent.extra["/clients"] = lambda body: (
        200,
        {
            "clients": [
                {
                    "org": "https://org.test/",
                    "state": "running",
                    "pending": "L9",
                    "ui_org_lock": "L1",
                    "ui_target": "L1",
                }
            ]
        },
    )
    installer, rt = installer_for(agent)
    session = rt.require_session()
    monkeypatch.setattr(session, "q", lambda name, params: {"lock_hash": "L1", "indexes": ["https://pi.test/b"]})
    status = rt.ui_env.check()  # type: ignore[union-attr]
    assert not status.update_available and status.pending == "L9" and status.restart_ready
    assert installer.restart_needed  # the hub's restart banner


def test_restart_ready():
    from tgzr.edge.nice_client.ui_env import UiStatus

    assert UiStatus(running="a", pending="b").restart_ready
    assert not UiStatus(running="a", pending="a").restart_ready
    assert not UiStatus(running="a").restart_ready
    assert not UiStatus(running="dev", pending="b").restart_ready  # --dev-repo


def test_no_pending_environment_without_a_row_for_this_org(monkeypatch):
    installer, rt = installer_for(FakeAgent())  # its /clients rows are other orgs'
    monkeypatch.setattr(rt.require_session(), "q", lambda name, params: {"lock_hash": "L1"})
    assert rt.ui_env.check().pending is None and not installer.restart_needed  # type: ignore[union-attr]


def test_an_agent_that_does_not_answer_is_an_error(monkeypatch):
    from tgzr.edge.nice_client.session import OrgUnavailable

    agent = FakeAgent()
    agent.extra["/clients"] = lambda body: (500, {"error": "boom"})
    _installer, rt = installer_for(agent)
    env = rt.ui_env
    assert env is not None
    monkeypatch.setattr(rt.require_session(), "q", lambda name, params: {"lock_hash": "L1"})
    with pytest.raises(OrgUnavailable, match="TGZR agent"):
        env.check()
    assert env.error is not None and "TGZR agent" in env.error


def test_under_dev_repo_changes_are_saved_without_a_restart():
    """``tgzr --dev-repo``: the client runs the repository's .venv (lock hash "dev"), and a
    restart too: no "restart to use it", the list is kept for a normal run."""
    agent = FakeAgent()
    agent.extra["/clients/overlay"] = lambda body: (200, {"lock_hash": "L2"})
    app = NiceApp("consumer")
    ref = app.require(PackageInstaller)
    rt = client_runtime("https://org.test", "tok", plugins=[app], agent=agent, lock_hash="dev")
    installer = ref.get()
    assert installer.dev_environment()
    installer.install("acme.notes")
    assert not installer.restart_needed and rt.ui_env.phase is Phase.IDLE  # type: ignore[union-attr]
    assert "--dev-repo" in rt.ui_env.note  # type: ignore[union-attr]
    assert rt.ui_env.user_packages() == ["acme.notes"]  # type: ignore[union-attr]
    assert not installer_for(agent)[0].dev_environment()


def test_editable_installs_name_their_folder():
    # The checkout's .venv installs every workspace package editable (uv sync --all-packages).
    source = editable_source("tgzr.edge.nice_client")
    assert source is not None and source.endswith("tgzr.edge.nice_client")
    assert editable_source("httpx") is None  # a wheel
    assert editable_source("no-such-package") is None


def test_an_update_the_agent_could_not_build_is_shown_not_offered():
    """The agent could not build the org's UI environment: a restart would start the same one
    again, so no "update available"; the Updates page says why."""
    from tgzr.edge.nice_client.ui_env import UiStatus

    status = UiStatus(running="aaa", org_lock="bbb")
    assert status.update_available and not status.update_failed
    status.failed = {"ccc": "no version of acme-tools==0.320"}
    assert status.update_failed and not status.update_available
    status.pending = "ddd"  # another one built since: offered
    assert not status.update_failed and status.restart_ready


def test_the_agent_says_which_builds_failed():
    agent = FakeAgent()
    row = {"org": "https://org.test", "pending": None, "ui_failed": {"ccc": "no version of acme-tools==0.320"}}
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    _installer, rt = installer_for(agent)
    state = rt.ui_env._agent_state()  # type: ignore[union-attr]
    assert state["pending"] is None and state["failed"] == {"ccc": "no version of acme-tools==0.320"}


def test_the_users_own_packages_are_not_an_update():
    """The org's lock never has the user's own packages: compared with what the agent derived
    from it (miyu: "update available" forever with packages from the hub)."""
    from tgzr.edge.nice_client.ui_env import UiStatus

    # Up to date: the agent derived "overlay" from the org's "org1", and runs it.
    status = UiStatus(running="overlay", org_lock="org1", agent_org_lock="org1", agent_target="overlay")
    assert not status.update_available
    # The org changed its lock since: an update (the restart lets the agent take it).
    status.org_lock = "org2"
    assert status.update_available
    # The agent targets another environment (built in the background, or a newer client).
    status = UiStatus(running="overlay", org_lock="org1", agent_org_lock="org1", agent_target="overlay2")
    assert status.update_available
    # The agent has not derived an environment from the org's lock yet: an update.
    assert UiStatus(running="a", org_lock="b").update_available


def test_after_a_change_of_packages_restart_waits_for_the_new_environment():
    agent = FakeAgent()
    agent.extra["/clients/overlay"] = lambda body: (200, {"lock_hash": "L2"})
    row: dict = {"org": "https://org.test", "pending": None, "ui_failed": {}, "ui_org_lock": "L1", "ui_target": "L2"}
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    installer, rt = installer_for(agent)
    env = rt.ui_env
    assert env.next_state() == ("none", "")  # type: ignore[union-attr]
    installer.install("acme.notes")
    assert "installing" in env.note  # type: ignore[union-attr]
    assert env.next_state() == ("building", "")  # type: ignore[union-attr]
    row["pending"] = "L2"  # built
    assert env.next_state() == ("ready", "")  # type: ignore[union-attr]
    row["pending"], row["ui_failed"] = None, {"L2": "no version of acme-notes==9"}
    assert env.next_state() == ("failed", "no version of acme-notes==9")  # type: ignore[union-attr]


def test_the_client_checks_for_updates_by_itself(monkeypatch):
    """The header's "update available" chip without a visit to Manage > Updates: checked at
    startup, retried each minute until a check succeeds, then every interval."""
    import threading
    import time

    from tgzr.edge.nice_client.ui_env import UiStatus

    _installer, rt = installer_for(None)
    env = rt.ui_env
    assert env is not None
    session = rt.require_session()
    signed_in = [False]
    monkeypatch.setattr(session, "signed_in", lambda: signed_in[0])
    calls: list[int] = []

    def check() -> UiStatus:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("org down")
        env.status = UiStatus(running="L1", org_lock="L2")
        return env.status

    monkeypatch.setattr(env, "check", check)
    assert env.check_quietly() is None and calls == []  # not signed in: the org is not asked
    signed_in[0] = True
    assert env.check_quietly() is None and calls == [1]  # failed: logged, no error raised
    monkeypatch.setattr("tgzr.edge.nice_client.ui_env.RETRY_INTERVAL", 0.05)
    stop = threading.Event()
    thread = env.watch(interval=30, stop=stop)
    deadline = time.monotonic() + 5
    while not (env.status and env.status.update_available) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert env.status is not None and env.status.update_available
    time.sleep(0.2)
    assert len(calls) == 2  # succeeded: the next check waits for the interval
    stop.set()
    thread.join(2)
    assert not thread.is_alive()


def test_the_org_is_asked_for_the_client_the_agent_installs(monkeypatch):
    """After TGZR was updated, the running client is older until its restart: what the org's
    packages need with that one (a conflict) is not the user's problem (andarta, 2026-12-30)."""
    agent = FakeAgent()
    row = {"org": "https://org.test", "pending": None, "ui_client": "tgzr.edge.nice_client==9.1"}
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    _installer, rt = installer_for(agent)
    asked = []
    monkeypatch.setattr(rt.require_session(), "q", lambda name, params: asked.append(params) or {"lock_hash": "L1"})
    rt.ui_env.check()  # type: ignore[union-attr]
    assert asked[0]["client"] == "tgzr.edge.nice_client==9.1"


def test_an_installation_ends_when_another_environment_is_wanted():
    agent = FakeAgent()
    agent.extra["/clients/overlay"] = lambda body: (200, {"lock_hash": "L2"})
    row: dict = {"org": "https://org.test", "pending": None, "ui_failed": {}, "ui_target": "L2"}
    agent.extra["/clients"] = lambda body: (200, {"clients": [row]})
    installer, rt = installer_for(agent)
    installer.install("acme.notes")
    assert rt.ui_env.next_state() == ("building", "")  # type: ignore[union-attr]
    row["ui_target"] = "L3"  # the org changed its lock meanwhile
    assert rt.ui_env.next_state() == ("none", "")  # type: ignore[union-attr]
