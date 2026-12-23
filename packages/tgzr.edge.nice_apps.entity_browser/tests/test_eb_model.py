"""The browser's rules, without UI."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from tgzr.edge.nice_apps.entity_browser.model import (
    Columns,
    Preferences,
    SearchPage,
    code_path,
    container_types,
    label,
    visible,
)


def row(code, parent=None, type_="task", name="", archived=False):
    return SimpleNamespace(id=f"id-{code}", code=code, name=name, type=type_, parent_id=parent, archived=archived)


P, Q = row("P", type_="project"), row("Q", type_="project")
T1, T2 = row("T1", "id-P"), row("T2", "id-P")


def test_preferences_defaults_and_bounds():
    assert Preferences() == Preferences(show_archived=False, label="name", column_width=240, show_details=True)
    with pytest.raises(ValidationError):
        Preferences(column_width=100)
    with pytest.raises(ValidationError):
        Preferences(label="title")


def test_search_page_summary():
    def page(n, number=0, more=False):
        return SearchPage("T", None, None, number, 50, [(T1, None)] * n, more)

    assert page(0).summary() == "Nothing found"
    assert page(3).summary() == "3 found"
    assert page(50, more=True).summary() == "1–50"
    assert page(2, number=1).summary() == "51–52"
    assert page(0, number=1).summary() == "No more results"


def test_labels():
    named = row("SH010", name="Opening shot")
    assert label(named, "name") == "Opening shot"
    assert label(named, "code") == "SH010"
    assert label(named, "both") == "SH010 · Opening shot"
    assert label(row("T1"), "name") == label(row("T1"), "both") == "T1"  # no name: the code


def test_visible_and_paths():
    old = row("OLD", archived=True)
    assert visible([T1, old], show_archived=False) == [T1]
    assert visible([T1, old], show_archived=True) == [T1, old]
    assert code_path([P, T1]) == "P / T1"


def test_container_types():
    types = [
        SimpleNamespace(name="project", allowed_parents=["org"]),
        SimpleNamespace(name="task", allowed_parents=["project"]),
    ]
    assert container_types(types) == {"org", "project"}


def test_select_opens_and_closes_columns():
    c = Columns()
    c.open_roots([P, Q])
    c.select(0, P, [T1, T2])
    assert [len(col.rows) for col in c.columns] == [2, 2] and c.path == [P]
    c.select(1, T1)  # not a container: no new column
    assert len(c.columns) == 2 and c.path == [P, T1] and c.selected is T1
    c.select(0, Q, [])  # another root: the columns after it close, Q's (empty) column opens
    assert [col.parent for col in c.columns] == [None, Q] and c.path == [Q]


def test_back_to():
    c = Columns()
    c.open_roots([P, Q])
    c.select(0, P, [T1, T2])
    c.select(1, T1)
    c.back_to(0)  # crumb "P": P stays selected, its column open, nothing selected in it
    assert c.path == [P] and len(c.columns) == 2 and c.columns[1].selected is None
    c.back_to(-1)  # crumb "Org"
    assert c.path == [] and len(c.columns) == 1


def test_from_chain_full_and_partial():
    c = Columns()
    c.from_chain([P, T1], [[P, Q], [T1, T2]])
    assert c.path == [P, T1] and len(c.columns) == 2
    c.from_chain([P], [[P, Q], [T1, T2]])  # P is a container: its children open
    assert c.path == [P] and c.columns[1].rows == [T1, T2]
    # T1 readable, its project not: the chain starts at T1, alone in the first column
    c.from_chain([T1], [[T1]])
    assert c.path == [T1] and c.columns[0].rows == [T1]


def test_replace_rows_keeps_or_drops_the_selection():
    c = Columns()
    c.open_roots([P, Q])
    c.select(0, P, [T1, T2])
    c.select(1, T2)
    assert c.replace_rows(1, [T1, T2]) and c.path == [P, T2]
    assert not c.replace_rows(1, [T1]) and c.path == [P]  # T2 gone (archived, moved, no access)
    assert not c.replace_rows(0, [Q]) and c.path == [] and len(c.columns) == 1
