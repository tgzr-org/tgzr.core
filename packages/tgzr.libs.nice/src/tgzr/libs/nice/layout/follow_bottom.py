"""``FollowBottom``: keep a scroll area at its bottom, like a chat.

Put it in a ``ui.scroll_area``, after the content. The area starts at the bottom and stays
there while the content grows or the area resizes (new rows, images that load late, an area
that was hidden), until the reader scrolls up: then it stays where they are, also when the rows
are drawn again. Scrolling back down follows again.
:meth:`FollowBottom.stick` goes to the bottom and follows again (a conversation opened, a
new message of one's own); :meth:`FollowBottom.release` stops following (before scrolling to
something else)::

    with ui.scroll_area() as area:
        rows()  # a refreshable: FollowBottom stays after it
        follow = FollowBottom()
    ...
    follow.stick()
"""

from __future__ import annotations

from nicegui import ui

__all__ = ["FollowBottom"]


class FollowBottom(ui.element, component="follow_bottom.js"):
    """Keeps the scroll area it is in at the bottom while its content grows (see the module)."""

    def __init__(self) -> None:
        super().__init__()

    def stick(self) -> None:
        """Scroll to the bottom and follow it again."""
        self.run_method("stick")

    def release(self) -> None:
        """Stop following until the reader scrolls back to the bottom."""
        self.run_method("release")
