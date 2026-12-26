"""Mentions (V3-D45): tokens, the text area with @/#, the picker, the sanitized rendering."""

from __future__ import annotations

from dataclasses import replace

from nicegui import ui
from tgzr.libs.nice.controls.mentions import (
    MentionInput,
    MentionPicker,
    Suggestion,
    mentions,
    render_mentions,
    to_display,
    token,
)

ZOE = Suggestion("member", "member:z1", "Zoe")
ZEKE = Suggestion("member", "member:z2", "Zeke")
LAYOUT = Suggestion("group", "group:layout", "layout")
SHOT = Suggestion("entity", "entity:e1", "PX / SH010", detail="Shot")
ASKED: list[tuple] = []


async def suggest(trigger, text, group):
    ASKED.append((trigger, text, group))
    if trigger == "entities":
        return [SHOT] if text.lower() in "px" else []
    people = [ZOE, ZEKE] if group == "layout" else [ZOE, ZEKE, LAYOUT]
    return [s for s in people if s.label.lower().startswith(text.lower())]


def test_tokens():
    text = f"Hi {token(ZOE)}, see {token(SHOT)} with {token(LAYOUT)}"
    assert text == "Hi @[Zoe](member:z1), see #[PX / SH010](entity:e1) with @[layout](group:layout)"
    assert mentions(text) == [
        ("member", "member:z1", "Zoe"),
        ("entity", "entity:e1", "PX / SH010"),
        ("group", "group:layout", "layout"),
    ]
    assert to_display(text) == "Hi @Zoe, see #PX / SH010 with @layout"


async def test_typing_suggests_and_choosing_stores_a_token(simulate):
    made: dict = {}
    ASKED.clear()

    def root():
        made["input"] = MentionInput(suggest, value=f"Hello {token(ZEKE)} ").mark("body")

    async with simulate(root) as user:
        await user.open("/")
        box: MentionInput = made["input"]
        assert box.area.value == "Hello @Zeke "  # shown with names, kept as tokens
        box.area.value = "Hello @Zeke and @zo"
        box.area.run_method = lambda *a, **k: None  # type: ignore[method-assign]
        await box._typed(type("E", (), {"args": {"value": box.area.value, "caret": len(box.area.value)}})())
        assert ASKED[-1] == ("people", "zo", None)
        await user.should_see(marker="mention-member:z1")
        box.choose(ZOE)
        assert box.area.value == "Hello @Zeke and @Zoe "
        assert box.text == "Hello @[Zeke](member:z2) and @[Zoe](member:z1) "

        box.area.value = box.area.value + "@layout:ze"  # a group's members
        await box._typed(type("E", (), {"args": {"value": box.area.value, "caret": len(box.area.value)}})())
        assert ASKED[-1] == ("people", "ze", "layout")
        box.area.value = box.area.value[: -len("@layout:ze")] + "#px"  # entities
        await box._typed(type("E", (), {"args": {"value": box.area.value, "caret": len(box.area.value)}})())
        assert ASKED[-1] == ("entities", "px", None)
        box.choose(SHOT)
        assert mentions(box.text)[-1] == ("entity", "entity:e1", "PX / SH010")


async def test_a_suggestion_may_have_a_dot(simulate):
    async def people(trigger, text, group):
        return [replace(ZOE, icon="person", dot="#43a047", dot_text="Online"), ZEKE]

    made: dict = {}

    def root():
        made["input"] = MentionInput(people)

    async with simulate(root) as user:
        await user.open("/")
        with made["input"]:
            await made["input"].show("people", "z")
        await user.should_see(marker=f"mention-dot-{ZOE.id}")
        await user.should_see(marker=f"mention-{ZEKE.id}")
        await user.should_not_see(marker=f"mention-dot-{ZEKE.id}")


async def test_picker_keeps_what_is_picked(simulate):
    made: dict = {}

    def root():
        made["picker"] = MentionPicker(suggest, kinds={"member", "group"}, value=[ZOE]).mark("to")

    async with simulate(root) as user:
        await user.open("/")
        picker: MentionPicker = made["picker"]
        found = await picker.search("la")
        assert found == [LAYOUT]
        picker.value = [ZOE.id, LAYOUT.id]
        assert picker.picked == [ZOE, LAYOUT]
        await picker.search("ze")  # new suggestions; the picked ones stay offered
        assert set(picker.options) >= {ZOE.id, LAYOUT.id, ZEKE.id}


async def test_a_clearable_single_picker_empties(simulate):
    made: dict = {}

    def root():
        made["picker"] = MentionPicker(suggest, multiple=False, clearable=True, value=[ZOE]).mark("one")

    async with simulate(root) as user:
        await user.open("/")
        picker: MentionPicker = made["picker"]
        assert picker.props.get("clearable") is True
        assert picker.picked == [ZOE]
        picker.value = None  # what the clear button sends
        assert picker.picked == []


async def test_render_is_sanitized_and_mentions_click(simulate):
    made: dict = {}
    clicked: list[str] = []

    def root():
        made["md"] = render_mentions(f"**Hi** {token(ZOE)} <script>alert(1)</script>", on_click=clicked.append)

    async with simulate(root) as user:
        await user.open("/")
        md: ui.markdown = made["md"]
        assert 'data-mention="member:z1"' in md.content and "@Zoe" in md.content
        assert md.props.get("sanitize") is True  # NiceGUI sanitizes in the browser
        for listener in md._event_listeners.values():
            listener.handler(type("E", (), {"args": "member:z1"})())
        assert clicked == ["member:z1"]
