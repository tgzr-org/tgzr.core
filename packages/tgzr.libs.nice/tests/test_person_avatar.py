from __future__ import annotations

from nicegui import ui
from nicegui.testing import User
from tgzr.libs.nice.controls.person_avatar import COLORS, avatar_color, person_avatar


async def test_the_picture_or_the_initial(user: User):
    @ui.page("/")
    def page() -> None:
        person_avatar("1", "zoe")
        person_avatar("2", "")
        person_avatar("3", "Bob", picture="https://id.example/bob.png", size=24)

    await user.open("/")
    await user.should_see("Z")
    await user.should_see("?")
    await user.should_not_see("B")
    [picture] = user.find(marker="avatar-picture").elements
    assert picture.source == "https://id.example/bob.png"


def test_a_person_keeps_their_color():
    assert avatar_color("1") == avatar_color("1")
    assert len({avatar_color(str(i)) for i in range(200)}) == len(COLORS)
