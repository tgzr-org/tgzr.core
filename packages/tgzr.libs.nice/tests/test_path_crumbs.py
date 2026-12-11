"""PathCrumbs: the sections go up, ``/`` lists what is below and goes down."""

from __future__ import annotations

import asyncio

from nicegui import ui
from tgzr.libs.nice.controls.path_crumbs import Crumb, PathCrumbs

PX, EP01, SH010 = Crumb("px", "PX", enabled=False), Crumb("ep01", "EP01"), Crumb("sh010", "SH010")


async def children(crumb: Crumb) -> list[Crumb]:
    if crumb.id == "ep01":
        return [SH010, Crumb("sh011", "SH011", detail="Shot 11")]
    return [Crumb("sh020", "SH020", detail="Shot 20")] if crumb.id == "sh010" else []


async def until(check) -> None:
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


async def test_up_and_down(simulate):
    picked: list[Crumb] = []

    def root():
        PathCrumbs([PX, EP01, SH010], children=children, on_pick=picked.append)

    async with simulate(root) as user:
        await user.open("/")
        assert not user.find(marker="path-crumb-0").elements.pop().enabled  # above where it may go
        assert isinstance(user.find(marker="path-crumb-2").elements.pop(), ui.label)  # where it is
        user.find(marker="path-crumb-1").click()
        await until(lambda: picked == [EP01])
        assert not user.find(marker="path-under-0").elements.pop().enabled  # PX's children: above too
        user.find(marker="path-under-1").click()  # EP01's children: SH010's siblings
        await user.should_see("Shot 11")
        user.find(marker="path-child-SH011").click()
        await until(lambda: picked[-1] == Crumb("sh011", "SH011", detail="Shot 11"))
        user.find(marker="path-under-2").click()  # below the path
        await user.should_see("Shot 20")
        user.find(marker="path-child-SH020").click()
        await until(lambda: picked[-1] == Crumb("sh020", "SH020", detail="Shot 20"))


async def test_nothing_below(simulate):
    async def go(crumb: Crumb) -> None:
        pass

    def root():
        PathCrumbs([Crumb("sh011", "SH011")], children=children, on_pick=go)

    async with simulate(root) as user:
        await user.open("/")
        user.find(marker="path-under-0").click()
        await user.should_see(marker="path-no-child")
