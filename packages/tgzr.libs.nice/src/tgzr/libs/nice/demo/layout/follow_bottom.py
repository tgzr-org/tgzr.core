"""Demo of tgzr.libs.nice.layout.follow_bottom."""

from __future__ import annotations

from nicegui import ui
from tgzr.libs.nice.layout.follow_bottom import FollowBottom

# A tall image that "loads late": its height arrives after the rows are drawn.
_TALL = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='200' height='240'%3E"
    "%3Crect width='200' height='240' fill='%234C8DFF'/%3E%3C/svg%3E"
)


def demo() -> None:
    count = {"n": 30}
    with ui.scroll_area().classes("w-96 h-72 border").mark("follow-demo-area"):
        with ui.column().classes("gap-1") as rows:
            for i in range(count["n"]):
                ui.label(f"Message {i + 1}")
        follow = FollowBottom()

    def add(text: str | None = None) -> None:
        count["n"] += 1
        with rows:
            ui.label(text or f"Message {count['n']}")

    def add_image() -> None:
        with rows:
            img = ui.element("img").classes("w-48")

        def load() -> None:
            img.props["src"] = _TALL
            img.update()

        ui.timer(0.8, load, once=True)  # the image arrives after the row is drawn

    with ui.row():
        ui.button("Add a message", on_click=lambda: add()).props("no-caps outline").mark("follow-demo-add")
        ui.button("Add an image (loads late)", on_click=add_image).props("no-caps outline").mark("follow-demo-image")
        ui.button("My own message (sticks)", on_click=lambda: (add("Mine"), follow.stick())).props(
            "no-caps outline"
        ).mark("follow-demo-mine")
    ui.label("Scroll up to read: new messages no longer pull you down, until you scroll back to the bottom.")
