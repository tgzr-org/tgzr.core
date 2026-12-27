import pytest
from nicegui import ui
from nicegui.events import SortableEventArguments
from nicegui.testing.user_interaction import UserInteraction
from tgzr.libs.nice.data.sortable import Sortable
from tgzr.libs.nice.demo.app import root as demo_root


def texts(container: ui.element) -> list[str]:
    return [child.text for child in container]


def sortend(item: ui.element, source: ui.element, target: ui.element, old_index: int, new_index: int) -> dict:
    """The event the browser sends from the source container when a drag ends."""
    return {
        "item_id": item.id,
        "from_id": source.id,
        "to_id": target.id,
        "old_index": old_index,
        "new_index": new_index,
    }


async def test_layout_follows_arguments_and_setters(simulate):
    made = {}

    def root():
        made["s"] = Sortable(vertical=False, wrap=True, align_items="end", group="g", animation=0.3)
        made["held"] = Sortable(touch_delay=0.15)

    async with simulate(root) as user:
        await user.open("/")
        s = made["s"]
        assert s._style["display"] == "flex"
        assert (s._style["flex-direction"], s._style["flex-wrap"], s._style["align-items"]) == (
            "row",
            "wrap",
            "flex-end",
        )
        assert s.options == {"animation": 300, "ghostClass": "opacity-50", "group": "g", "disabled": False}

        held = made["held"].options
        assert (held["delay"], held["delayOnTouchOnly"]) == (150, True)

        s.vertical, s.wrap, s.align_items = True, False, None
        assert (s._style["flex-direction"], s._style["flex-wrap"], s._style["align-items"]) == (
            "column",
            "nowrap",
            "flex-start",
        )
        s.vertical = False
        assert s._style["align-items"] == "center"  # the default for a row
        s.align_items = "stretch"
        assert s._style["align-items"] == "stretch"

        s.group, s.animation = "other", 0.05
        s.disable()
        assert s.options == {"animation": 50, "ghostClass": "opacity-50", "group": "other", "disabled": True}
        s.enable()
        assert s.options["disabled"] is False
        with pytest.raises(ValueError):
            s.align_items = "middle"


async def test_move_within_a_container_reorders_then_notifies(simulate):
    made, events = {}, []

    def root():
        with Sortable(on_change=lambda e: events.append((e, texts(e.sender)))) as s:
            for text in "abcd":
                ui.label(text)
        made["s"] = s

    async with simulate(root) as user:
        await user.open("/")
        s = made["s"]
        b = list(s)[1]
        user.find(Sortable).trigger("sortend", sortend(b, s, s, 1, 3))
        assert texts(s) == ["a", "c", "d", "b"]
        assert len(events) == 1
        e, order_seen = events[0]
        assert isinstance(e, SortableEventArguments)
        assert (e.sender, e.item, e.source, e.target, e.old_index, e.new_index) == (s, b, s, s, 1, 3)
        assert order_seen == ["a", "c", "d", "b"]  # already updated when the handler runs


async def test_move_between_containers_notifies_source_then_target(simulate):
    made, seen = {}, []

    def root():
        with Sortable(group="k", on_change=lambda e: seen.append(("left", e.sender, e.item.text))) as left:
            for text in "ab":
                ui.label(text)
        with Sortable(group="k").on_change(lambda e: seen.append(("right", e.sender, e.item.text))) as right:
            ui.label("x")
        left.mark("left")
        made.update(left=left, right=right)

    async with simulate(root) as user:
        await user.open("/")
        left, right = made["left"], made["right"]
        a = list(left)[0]
        user.find(marker="left").trigger("sortend", sortend(a, left, right, 0, 1))
        assert texts(left) == ["b"]
        assert texts(right) == ["x", "a"]
        assert a.parent_slot.parent is right
        assert seen == [("left", left, "a"), ("right", right, "a")]


async def test_deleted_item_is_ignored(simulate):
    made, events = {}, []

    def root():
        with Sortable(on_change=events.append) as s:
            ui.label("a")
        made["s"] = s

    async with simulate(root) as user:
        await user.open("/")
        s = made["s"]
        user.find(Sortable).trigger(
            "sortend", {"item_id": 99999, "from_id": s.id, "to_id": s.id, "old_index": 0, "new_index": 0}
        )
        assert texts(s) == ["a"] and events == []


async def test_demo_app_lists_elements_and_shows_their_page(simulate):
    async with simulate(demo_root) as user:
        await user.open("/")
        await user.should_see("tgzr.libs.nice")
        await user.should_see("data.sortable")
        section = next(el for el in user.find(content="Sortable").elements if isinstance(el, ui.item_section))
        UserInteraction(user, {section.parent_slot.parent}, None).click()  # the drawer item holding "Sortable"
        await user.should_see("from tgzr.libs.nice.data.sortable import Sortable")
        await user.should_see("Vertical list")
        await user.should_see('Two lists sharing group="kanban"')
        assert len(user.find(kind=Sortable).elements) == 5  # list, row, 2 kanban columns, playground

        # the vertical list's on_change updates its order label
        model = next(
            el for el in user.find(content="Model").elements if isinstance(el, ui.label) and el.text == "Model"
        )
        tasks = model.parent_slot.parent
        assert isinstance(tasks, Sortable)
        rig = list(tasks)[1]
        tasks.mark("tasks")
        user.find(marker="tasks").trigger("sortend", sortend(rig, tasks, tasks, 1, 4))
        await user.should_see("Rig: 1 → 4. Order: Model, Animate, Light, Render, Rig")


async def test_demo_deep_link(simulate):
    async with simulate(demo_root) as user:
        await user.open("/data.sortable/Sortable")
        await user.should_see("Wrapping row")
        await user.open("/data.nothing/Nope")
        await user.should_see("Unknown element: data.nothing.Nope")
