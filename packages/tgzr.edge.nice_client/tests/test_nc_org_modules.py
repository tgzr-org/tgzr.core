"""V3-D40: an app's pages check the org modules they need (``modules_available``)."""

from __future__ import annotations

from typing import Any

import pytest
from nc_helpers import FakeAgent, client_runtime
from nc_live import *  # noqa: F403 - the live org fixtures
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_client import runtime as runtime_module
from tgzr.edge.nice_client.apps import NiceApp
from tgzr.edge.nice_client.session import OrgUnavailable
from tgzr.edge.nice_client.ui import build_ui, prepare


class FakeSession:
    """Only what the module check reads: ``GET /info``."""

    def __init__(self, modules: dict[str, str]) -> None:
        self.modules = modules
        self.calls = 0
        self.down = False

    def org_info(self) -> dict[str, Any]:
        self.calls += 1
        if self.down:
            raise OrgUnavailable("connection refused")
        return {"modules": [{"namespace": ns, "version": v} for ns, v in self.modules.items()]}


def runtime_with(app: NiceApp, modules: dict[str, str]):
    rt = client_runtime("https://org.test", None, plugins=[app])
    session = FakeSession(modules)
    rt.session = session  # type: ignore[assignment]
    return rt, session


async def test_missing_modules_in_words_and_cached(monkeypatch):
    app = NiceApp("needs")
    rt, session = runtime_with(app, {"tasks": "1.2.0", "directory": "0.9"})
    assert await app.missing_modules(["tasks>=1.0,<2"]) == []
    assert await app.missing_modules(["notes", "directory>=1.0"]) == [
        "notes (not installed)",
        "directory>=1.0 (the org has 0.9)",
    ]
    assert session.calls == 1  # kept for MODULES_TTL
    session.modules["notes"] = "1.0"  # installed meanwhile
    monkeypatch.setattr(runtime_module, "MODULES_TTL", 0.0)
    assert await app.missing_modules(["notes"]) == []
    assert session.calls == 2
    with pytest.raises(ValueError, match="invalid module spec"):
        await app.missing_modules(["tasks[org]"])


@pytest.fixture
def guarded() -> NiceApp:
    app = NiceApp("guarded")

    @app.page("/")
    async def board() -> None:
        if not await app.modules_available(["tasks>=1.0"]):
            return
        ui.label("The board").mark("board")

    return app


@pytest.fixture
def live(nc_live, issuer, guarded, monkeypatch):
    """A signed-in client of the live org running ``guarded``; ``modules`` is what the
    org's /info says it has (the test sets it), ``down`` makes /info fail."""
    url, _ids = nc_live
    rt = client_runtime(url, issuer.token(sub="alice"), plugins=[guarded], agent=FakeAgent())
    fake = FakeSession({})
    monkeypatch.setattr(rt.require_session(), "org_info", fake.org_info)
    prepare(rt)
    build_ui(rt)
    yield fake
    if rt.document_push is not None:
        rt.document_push.stop()
    if rt.document_sync is not None:
        rt.document_sync.cancel()


async def test_a_guarded_page_shows_what_is_missing(user: User, live):
    live.modules["tasks"] = "0.9"
    await user.open("/apps/guarded")
    await user.should_see("tasks>=1.0 (the org has 0.9)", marker="modules-missing")
    await user.should_see("Ask an org admin")
    await user.should_not_see(marker="board")


async def test_a_guarded_page_shows_when_the_org_has_the_module(user: User, live):
    live.modules["tasks"] = "1.3"
    await user.open("/apps/guarded")
    await user.should_see(marker="board")
    await user.should_not_see(marker="modules-missing")


async def test_a_guarded_page_with_the_org_down(user: User, live):
    live.down = True
    await user.open("/apps/guarded")
    await user.should_see(marker="unavailable")
    await user.should_not_see(marker="board")
