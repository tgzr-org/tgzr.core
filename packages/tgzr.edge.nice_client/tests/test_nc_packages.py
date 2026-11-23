"""The user's packages: an overlay on the org's UI lock, built by the agent
(V3-D22), behind the unchanged ``PackageInstaller`` service the hub uses."""

from __future__ import annotations

import pytest
from nc_helpers import FakeAgent, client_runtime
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.installer import InstallError, PackageInstaller, PackageState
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


def test_an_agent_without_overlays_keeps_the_change():
    installer, rt = installer_for(FakeAgent())  # 404 on /clients/overlay
    installer.install("acme.notes")
    assert "does not build your own packages yet" in rt.ui_env.note  # type: ignore[union-attr]
    assert rt.ui_env.user_packages() == ["acme.notes"]  # type: ignore[union-attr]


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
