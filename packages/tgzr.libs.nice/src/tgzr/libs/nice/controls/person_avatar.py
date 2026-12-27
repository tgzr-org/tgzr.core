"""A person as a small round picture, or their initial on a color of their own::

    from tgzr.libs.nice.controls.person_avatar import person_avatar

    person_avatar(member_id, "Zoe", picture=url, size=24)

``key`` identifies the person: it chooses the color, so the same person has the same one
everywhere. What goes with an avatar (a presence dot, a name) is up to the page.
"""

from __future__ import annotations

import hashlib

from nicegui import ui

__all__ = ["avatar_color", "person_avatar"]

COLORS = (
    "red-7",
    "pink-7",
    "purple-7",
    "deep-purple-7",
    "indigo-7",
    "blue-8",
    "cyan-8",
    "teal-7",
    "green-8",
    "orange-9",
    "brown-6",
    "blue-grey-7",
)


def avatar_color(key: str) -> str:
    """The person's color, a Quasar color name."""
    return COLORS[int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(COLORS)]


def person_avatar(key: str, name: str, *, picture: str | None = None, size: int = 32) -> ui.avatar:
    """The avatar of the person ``key``; ``size`` in pixels."""
    color = None if picture else avatar_color(key)
    with ui.avatar(color=color, text_color="white", size=f"{size}px", font_size=f"{size * 0.47:.0f}px") as avatar:
        if picture:
            ui.image(picture).classes("rounded-full").mark("avatar-picture")
        else:
            ui.label((name[:1] or "?").upper()).classes("font-bold")
    return avatar
