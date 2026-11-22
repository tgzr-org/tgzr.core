from __future__ import annotations

import json

import pytest
from tgzr.edge.nice_apps.example.notes import NoteStore


def test_notes_persist(tmp_path):
    path = tmp_path / "apps" / "example" / "notes.json"
    store = NoteStore(path)
    assert store.count == 0 and not path.exists()
    store.add("  first\nsecond line ")
    store.add("other")
    assert store.count == 2 and store.get(0).text == "first\nsecond line"
    assert [n["text"] for n in json.loads(path.read_text())] == ["first\nsecond line", "other"]
    again = NoteStore(path)
    assert [n.text for n in again.all()] == ["first\nsecond line", "other"]
    assert again.remove(0).text == "first\nsecond line" and again.count == 1
    assert [n.text for n in NoteStore(path).all()] == ["other"]


def test_errors():
    store = NoteStore(None)
    with pytest.raises(ValueError, match="needs some text"):
        store.add("   ")
    for i in (-1, 0):
        with pytest.raises(IndexError):
            store.get(i)
