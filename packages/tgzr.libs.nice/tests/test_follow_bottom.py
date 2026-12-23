"""FollowBottom: its Python side. The following itself runs in the browser (follow_bottom.js):
checked with Playwright on the demo (opened, new rows, late images, reading higher up)."""

from __future__ import annotations

from nicegui import ui
from tgzr.libs.nice.layout.follow_bottom import FollowBottom


async def test_stick_and_release_reach_the_browser(simulate, monkeypatch):
    made: dict = {}

    def root():
        with ui.scroll_area():
            ui.label("a row")
            made["f"] = FollowBottom()

    async with simulate(root) as user:
        await user.open("/")
        f: FollowBottom = made["f"]
        called: list[str] = []
        monkeypatch.setattr(f, "run_method", lambda name, *a, **k: called.append(name))
        f.stick()
        f.release()
        assert called == ["stick", "release"]
