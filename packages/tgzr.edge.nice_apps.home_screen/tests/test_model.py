"""The layout rules, without any UI."""

from __future__ import annotations

import pytest
from tgzr.edge.nice_apps.home_screen import model
from tgzr.edge.nice_apps.home_screen.model import DOCK, HomeScreens, LayoutError, Placement, Screen

W = "widget:x:w"


def _doc(**kwargs) -> HomeScreens:
    return HomeScreens(screens=[Screen(id="s1", title="One"), Screen(id="s2", title="Two")], **kwargs)


def test_place_checks_bounds_overlap_and_sizes():
    doc, p = model.place(_doc(), "s1", W, 0, 0, (2, 2))
    assert doc.screen("s1").placements == [p] and p.cells() == {(0, 0), (1, 0), (0, 1), (1, 1)}
    with pytest.raises(LayoutError, match="taken by another widget"):
        model.place(doc, "s1", W, 1, 1)
    with pytest.raises(LayoutError, match="do not fit there on screen 'One' \\(8x5\\)"):
        model.place(doc, "s1", W, 7, 0, (2, 1))
    with pytest.raises(LayoutError, match="at least 2x2 cells, at most 3x3"):
        model.place(doc, "s1", W, 4, 0, (1, 1), min_size=(2, 2), max_size=(3, 3))
    with pytest.raises(LayoutError, match="do not fit there on the dock"):
        model.place(doc, DOCK, W, 0, 0, (1, 2))
    assert _doc().screen("s1").placements == []  # never changed in place


def test_move_within_and_between_grids():
    doc, p = model.place(_doc(), "s1", W, 0, 0, (2, 2))
    doc = model.move(doc, p.id, "s1", 1, 1)  # overlaps its own old cells: fine
    assert doc.find(p.id) == ("s1", p.model_copy(update={"col": 1, "row": 1}))
    doc = model.move(doc, p.id, DOCK, 3, 0)  # into the dock: one row
    grid, moved = doc.find(p.id)
    assert grid == DOCK and (moved.col, moved.row, moved.col_span, moved.row_span) == (3, 0, 2, 1)
    assert doc.screen("s1").placements == []
    with pytest.raises(LayoutError, match="needs 2 rows: it cannot go in the dock"):
        tall = model.update(model.move(doc, p.id, "s2", 0, 0), p.id, span=(2, 2))
        model.move(tall, p.id, DOCK, 0, 0, min_size=(1, 2))


def test_move_to_screen_takes_the_first_free_spot():
    doc, a = model.place(_doc(), "s2", W, 0, 0, (2, 1))
    doc, b = model.place(doc, "s1", W, 5, 4, (2, 1))
    doc = model.move_to_screen(doc, b.id, "s2")
    assert doc.find(b.id)[1].col == 2 and doc.find(b.id)[1].row == 0
    full = _doc(columns=2, rows=1)
    full, c = model.place(full, "s2", W, 0, 0, (2, 1))
    full, d = model.place(full, "s1", W, 0, 0)
    with pytest.raises(LayoutError, match="No room for 1x1 cells on screen 'Two'"):
        model.move_to_screen(full, d.id, "s2")


def test_update_span_widget_and_options():
    doc, p = model.place(_doc(), "s1", W, 0, 0)
    doc, q = model.place(doc, "s1", W, 2, 0)
    doc = model.update(doc, p.id, widget="widget:x:other", span=(2, 3), options={"limit": 4})
    _, changed = doc.find(p.id)
    assert (changed.widget, changed.col_span, changed.row_span, changed.options) == (
        "widget:x:other",
        2,
        3,
        {"limit": 4},
    )
    with pytest.raises(LayoutError, match="taken by another widget"):
        model.update(doc, p.id, span=(3, 1))
    with pytest.raises(LayoutError, match="no longer on the home screen"):
        model.update(doc, "ghost", span=(1, 1))


def test_fit_span_shrinks_to_the_room_left():
    doc, _ = model.place(_doc(), "s1", W, 2, 0)
    assert model.fit_span(doc, "s1", 0, 0, (4, 2)) == (2, 2)
    assert model.fit_span(doc, "s1", 0, 0, (4, 2), min_size=(3, 1)) is None
    assert model.fit_span(doc, "s1", 7, 4, (2, 2)) == (1, 1)


def test_grid_resize_is_refused_while_widgets_would_not_fit():
    doc, _ = model.place(_doc(), "s1", W, 6, 0, (2, 1))
    doc, _ = model.place(doc, DOCK, "widget:x:docked", 7, 0)
    with pytest.raises(LayoutError, match=r"widget:x:docked in the dock, widget:x:w on screen 'One'"):
        model.resize_grids(doc, 6, 5, 6)
    assert (model.resize_grids(doc, 10, 3, 8).columns, model.resize_grids(doc, 10, 3, 8).rows) == (10, 3)


def test_screens_add_edit_delete_reorder():
    doc, s3 = model.add_screen(_doc())
    assert s3.title == "Screen 3" and s3.color == model.PALETTE[2]
    doc = model.edit_screen(doc, s3.id, title="  Work ", color="#000000")
    assert (doc.screen(s3.id).title, doc.screen(s3.id).color) == ("Work", "#000000")
    with pytest.raises(LayoutError, match="needs a title"):
        model.edit_screen(doc, s3.id, title=" ")
    doc = model.move_screen(doc, 2, 0)
    assert [s.id for s in doc.screens] == [s3.id, "s1", "s2"]
    doc = model.delete_screen(model.delete_screen(doc, "s1"), "s2")
    with pytest.raises(LayoutError, match="at least one screen"):
        model.delete_screen(doc, s3.id)
    with pytest.raises(LayoutError, match="changed meanwhile"):
        model.reorder_screens(doc, ["s1"])


def test_default_layout_has_stable_ids_and_overflows_to_more_screens():
    base = HomeScreens(columns=2, rows=1, dock=[Placement(id="d", widget=W)])
    doc = model.default_layout(["a", "b", "c"], "widget:home_screen:app", base=base)
    assert [s.title for s in doc.screens] == ["Home", "Apps 2"]
    assert [(p.id, p.col, p.row, p.options) for p in doc.screens[0].placements] == [
        ("default-a", 0, 0, {"app": "a"}),
        ("default-b", 1, 0, {"app": "b"}),
    ]
    assert doc.dock == base.dock
    assert doc == model.default_layout(["a", "b", "c"], "widget:home_screen:app", base=base)
    assert len(model.default_layout([], "w").screens) == 1  # always one screen


def _dock(columns: int) -> list[tuple[str, int, int]]:
    return [(p.widget, p.col, p.col_span) for p in model.default_dock(columns, "help", "clock", "preferences")]


def test_default_dock_help_left_clock_center_preferences_right():
    assert _dock(8) == [("help", 0, 1), ("clock", 3, 2), ("preferences", 7, 1)]
    assert _dock(5) == [("help", 0, 1), ("clock", 1, 2), ("preferences", 4, 1)]
    assert _dock(4) == [("help", 0, 1), ("clock", 1, 2), ("preferences", 3, 1)]
    assert _dock(3) == [("help", 0, 1), ("clock", 1, 1), ("preferences", 2, 1)]
    assert _dock(2) == [("help", 0, 1), ("preferences", 1, 1)]
    assert _dock(1) == [("help", 0, 1)]


def test_default_layout_uses_the_default_dock_only_when_the_dock_is_empty():
    dock = model.default_dock(8, "help", "clock", "preferences")
    doc = model.default_layout(["a"], "w", dock=dock)
    assert [p.id for p in doc.dock] == ["default-help", "default-clock", "default-preferences"]
    assert doc == model.default_layout(["a"], "w", dock=model.default_dock(8, "help", "clock", "preferences"))
    own = HomeScreens(dock=[Placement(id="mine", widget=W)])
    assert [p.id for p in model.default_layout(["a"], "w", base=own, dock=dock).dock] == ["mine"]


def test_the_document_round_trips_without_its_defaults():
    doc, p = model.place(_doc(), "s1", W, 0, 0)
    stored = doc.model_dump(mode="json", exclude_defaults=True)
    assert stored["screens"][0]["placements"] == [{"id": p.id, "widget": W}]
    assert HomeScreens.model_validate(stored) == doc


def test_appearance():
    doc = model.set_appearance(_doc(), tile_opacity=0.456)
    assert (doc.tile_opacity, doc.dock_opacity, doc.dock_height) == (0.46, 0.5, 96)
    doc = model.set_appearance(doc, dock_opacity=0.3, dock_height=160)
    assert (doc.tile_opacity, doc.dock_opacity, doc.dock_height) == (0.46, 0.3, 160)
    with pytest.raises(LayoutError, match="from 0 to 1"):
        model.set_appearance(doc, dock_opacity=1.5)
    assert model.set_appearance(doc, size=150).size == 150 and doc.size == 100
    assert not model.set_appearance(doc, dock_chrome=False).dock_chrome and doc.dock_chrome
    assert not model.set_appearance(doc, shortcut_tooltips=False).shortcut_tooltips and doc.shortcut_tooltips
    with pytest.raises(LayoutError, match="from 50% to 200%"):
        model.set_appearance(doc, size=300)
    with pytest.raises(LayoutError, match="from 48 to 320 pixels"):
        model.set_appearance(doc, dock_height=20)


def test_the_welcome_is_shown_until_hidden_and_keeps_the_ticked_steps():
    doc = HomeScreens()
    assert doc.show_welcome is True and doc.welcome_steps == []
    hidden = model.set_welcome(doc, False)
    assert hidden.show_welcome is False and doc.show_welcome is True  # a new document
    doc = model.set_welcome_step(hidden, "pin", True)
    doc = model.set_welcome_step(doc, "hub", True)
    doc = model.set_welcome_step(doc, "pin", True)  # once
    assert doc.welcome_steps == ["hub", "pin"]
    assert model.set_welcome_step(doc, "hub", False).welcome_steps == ["pin"]
    assert model.set_welcome(doc, True).welcome_steps == ["hub", "pin"]
    with pytest.raises(model.LayoutError):
        model.set_welcome_step(doc, "", True)
