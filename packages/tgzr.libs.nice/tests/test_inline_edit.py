"""InlineEdit: shown, edited in place, the value asked for dimmed while it is written, the
old one back when refused."""

from __future__ import annotations

import asyncio

from tgzr.libs.nice.controls.inline_edit import PENDING, InlineEdit

CHOICES = {"todo": ("To do", "grey"), "done": ("Done", "green")}


async def until(check) -> None:
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


def _text(user) -> str:
    return user.find(marker="inline-edit-text").elements.pop().text


async def test_a_choice_shows_pending_until_written(simulate):
    go = asyncio.Event()
    written: list[str] = []
    edits: list[InlineEdit] = []

    async def save(value: str) -> bool:
        await go.wait()
        written.append(value)
        return True

    def root():
        edits.append(InlineEdit("todo", choices=CHOICES, save=save))

    async with simulate(root) as user:
        await user.open("/")
        [edit] = edits
        assert _text(user) == "To do"
        assert user.find(marker="inline-edit-color").elements.pop().text_color == "grey"
        user.find(marker="inline-edit-edit").click()
        await user.should_see(marker="inline-edit-select")
        [select] = user.find(marker="inline-edit-select").elements
        assert list(select.options) == ["", "todo", "done"]
        select.set_value("done")
        await until(lambda: edit.state == "pending")
        assert _text(user) == "Done"  # the value asked for, dimmed
        assert set(PENDING.split()) <= set(edit.classes)
        await user.should_see(marker="inline-edit-pending")
        user.find(marker="inline-edit-edit").click()  # takes no click while waiting
        assert edit.state == "pending"
        go.set()
        await until(lambda: edit.state == "shown")
        assert written == ["done"]
        assert edit.value == "done" and _text(user) == "Done"
        assert not set(PENDING.split()) & set(edit.classes)
        await user.should_not_see(marker="inline-edit-pending")


async def test_refused_shows_the_old_value_again(simulate):
    edits: list[InlineEdit] = []

    async def save(value: str) -> bool:
        return False  # refused (the caller told why)

    def root():
        edits.append(InlineEdit("", save=save))

    async with simulate(root) as user:
        await user.open("/")
        [edit] = edits
        assert _text(user) == "—"
        await user.should_not_see(marker="inline-edit-color")  # no choices: no color
        user.find(marker="inline-edit-edit").click()
        await user.should_see(marker="inline-edit-input")
        user.find(marker="inline-edit-input").type("blocked").trigger("keydown.enter")
        await until(lambda: edit.state == "shown")
        assert edit.value == "" and _text(user) == "—"


async def test_escape_cancels_and_fresh_choices_are_read_when_an_edit_starts(simulate):
    edits: list[InlineEdit] = []
    reads: list[int] = []

    async def fresh():
        reads.append(1)
        return {**CHOICES, "omit": ("Omitted", None)}

    async def save(value: str) -> bool:
        raise AssertionError("not saved")

    def root():
        edits.append(InlineEdit("todo", choices=CHOICES, fresh_choices=fresh, save=save))

    async with simulate(root) as user:
        await user.open("/")
        [edit] = edits
        user.find(marker="inline-edit-edit").click()
        await user.should_see(marker="inline-edit-select")
        assert reads == [1]
        assert list(user.find(marker="inline-edit-select").elements.pop().options) == ["", "todo", "done", "omit"]
        user.find(marker="inline-edit-select").trigger("keydown.escape")
        await until(lambda: edit.state == "shown")
        assert _text(user) == "To do"
