"""The attention item in the header: the count, each app's part, a part opens its app."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from nicegui import ui
from nicegui.testing import User
from tgzr.edge.nice_apps.home_screen import attention as mod
from tgzr.orgs.contract.builtins.org import Attention, AttentionResult


class FakeSession:
    def __init__(self) -> None:
        self.answer = AttentionResult(count=3, by_module={"talky": 2, "messages": 1, "tasks": 0})
        self.asked = 0

    def q(self, ref, params):
        assert ref.name == "org.attention"
        self.asked += 1
        return self.answer


@pytest.fixture
def fake(monkeypatch):
    session = FakeSession()
    talky = SimpleNamespace(name="talky", title="Talky", icon="forum", url=lambda p: "/apps/talky" + p)
    manager = SimpleNamespace(with_main_page=lambda: [talky])
    monkeypatch.setattr(mod, "app", SimpleNamespace(context=SimpleNamespace(session=session, manager=manager)))
    monkeypatch.setattr(mod, "attention", mod.Attention())
    return session


def test_refresh_reads_the_count_at_most_every_few_seconds(fake):
    mod.refresh(True)
    assert mod.counts() == {"count": 3, "by_module": {"talky": 2, "messages": 1, "tasks": 0}}
    version = mod.attention.version
    mod.refresh()  # too soon: not asked again
    assert fake.asked == 1
    fake.answer = AttentionResult(count=0, by_module={})
    mod.refresh(True)
    assert mod.attention.count == 0 and mod.attention.version == version + 1


async def test_the_item_shows_the_count_and_each_apps_part(user: User, fake, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(mod.ui.navigate, "to", opened.append)

    @ui.page("/attention-test")
    def page() -> None:
        mod.attention_item(None, "/")  # type: ignore[arg-type]

    mod.refresh(True)
    await user.open("/attention-test")
    await user.should_see("3", marker="attention-count")
    user.find(marker="attention-item").click()
    await user.should_see(marker="attention-menu-talky", retries=50)
    await user.should_see(marker="attention-menu-messages")  # no app of that name: its namespace
    await user.should_not_see(marker="attention-menu-tasks")  # nothing to count
    user.find(marker="attention-menu-talky").click()
    assert opened == ["/apps/talky/"]


async def test_a_module_says_what_it_is_about(user: User, fake, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(mod.ui.navigate, "to", opened.append)
    detail = Attention(count=2, text="2 mentions of you", page="/mentions")
    fake.answer = AttentionResult(count=2, by_module={"talky": 2}, details={"talky": detail})

    @ui.page("/attention-details")
    def page() -> None:
        mod.attention_item(None, "/")  # type: ignore[arg-type]

    mod.refresh(True)
    await user.open("/attention-details")
    user.find(marker="attention-item").click()
    await user.should_see("2 mentions of you", retries=50)
    user.find(marker="attention-menu-talky").click()
    assert opened == ["/apps/talky/mentions"]
