"""Event JSON Schemas (event-store.md "Event JSON Schemas"; M1 acceptance "Schemas").

Each test declares its own versions of one event class (plain DomainEvent
subclasses, not registered with an aggregate), as a module would over time.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tgzr.orgs.eventstore import DomainEvent
from tgzr.orgs.eventstore.schemas import (
    check_schemas,
    compatibility_problems,
    event_schema,
    export_schemas,
    schema_path,
)

TOPIC = "estest.Card.Changed"


def _v1() -> type[DomainEvent]:
    class Changed(DomainEvent):
        TOPIC = "estest.Card.Changed"
        PERSONAL_FIELDS = ("author",)
        title: str
        author: str | None = None

    return Changed


def test_event_schema_keywords() -> None:
    schema = event_schema(_v1())
    assert schema["x-tgzr-event-type"] == TOPIC
    assert schema["x-tgzr-schema-version"] == 1
    assert schema["properties"]["author"]["x-tgzr-personal"] is True
    assert "x-tgzr-personal" not in schema["properties"]["title"]
    assert "x-tgzr-data-subject" not in schema  # the stream id is the subject

    class Mentioned(DomainEvent):
        TOPIC = "estest.Card.Mentioned"
        PERSONAL_FIELDS = ("who_name",)
        DATA_SUBJECT = "who"
        who: str
        who_name: str

    assert event_schema(Mentioned)["x-tgzr-data-subject"] == "who"


def test_export_then_check_passes(tmp_path: Path) -> None:
    cls = _v1()
    written = export_schemas([cls], tmp_path)
    assert written == [schema_path(tmp_path, TOPIC, 1)]
    assert written[0].as_posix().endswith(f"schemas/events/{TOPIC}/v1.json")
    assert check_schemas([cls], tmp_path) == []
    assert export_schemas([cls], tmp_path) == []  # unchanged: nothing rewritten


def test_missing_schema_file(tmp_path: Path) -> None:
    problems = check_schemas([_v1()], tmp_path)
    assert len(problems) == 1 and "no schema file for v1" in problems[0] and "schemas export" in problems[0]


def test_incompatible_change_without_version_bump_fails(tmp_path: Path) -> None:
    export_schemas([_v1()], tmp_path)

    class Changed(DomainEvent):  # title became an int, same class_version
        TOPIC = "estest.Card.Changed"
        PERSONAL_FIELDS = ("author",)
        title: int
        author: str | None = None

    problems = check_schemas([Changed], tmp_path)
    assert len(problems) == 1
    assert "changed incompatibly" in problems[0]
    assert "property 'title' changed" in problems[0]
    assert "bump class_version to 2 and add upcast_v1_v2" in problems[0]


def test_removed_or_new_required_property_is_incompatible(tmp_path: Path) -> None:
    export_schemas([_v1()], tmp_path)

    class Removed(DomainEvent):
        TOPIC = "estest.Card.Changed"
        title: str

    class NewRequired(DomainEvent):
        TOPIC = "estest.Card.Changed"
        PERSONAL_FIELDS = ("author",)
        title: str
        author: str | None = None
        due: str

    (removed,) = check_schemas([Removed], tmp_path)
    assert "property 'author' was removed" in removed and "bump class_version" in removed
    (required,) = check_schemas([NewRequired], tmp_path)
    assert "new property 'due' has no default" in required and "became required" in required


def test_personal_flag_change_is_incompatible(tmp_path: Path) -> None:
    export_schemas([_v1()], tmp_path)

    class NoLongerPersonal(DomainEvent):
        TOPIC = "estest.Card.Changed"
        title: str
        author: str | None = None

    (problem,) = check_schemas([NoLongerPersonal], tmp_path)
    assert "property 'author' changed" in problem


def test_compatible_change_reports_stale_not_incompatible(tmp_path: Path) -> None:
    export_schemas([_v1()], tmp_path)

    class Changed(DomainEvent):  # a new optional field with a default, and a description
        """Now documented."""

        TOPIC = "estest.Card.Changed"
        PERSONAL_FIELDS = ("author",)
        title: str
        author: str | None = None
        color: str = "grey"

    (problem,) = check_schemas([Changed], tmp_path)
    assert "stale" in problem and "schemas export" in problem
    assert "incompatibl" not in problem and "bump" not in problem
    export_schemas([Changed], tmp_path)
    assert check_schemas([Changed], tmp_path) == []


def test_compatibility_problems_ignores_cosmetic_keywords_but_not_fields_named_like_them() -> None:
    old: dict[str, Any] = {
        "title": "Changed",
        "description": "old",
        "properties": {"title": {"type": "string", "title": "Title"}, "description": {"type": "string"}},
        "required": ["title", "description"],
    }
    cosmetic = json.loads(json.dumps(old))
    cosmetic["description"] = "new words"
    cosmetic["properties"]["title"]["title"] = "The title"
    assert compatibility_problems(old, cosmetic) == []
    # Fields called "title" and "description" are properties, not cosmetic keywords.
    retyped = json.loads(json.dumps(old))
    retyped["properties"]["title"]["type"] = "integer"
    del retyped["properties"]["description"]
    problems = compatibility_problems(old, retyped)
    assert "property 'title' changed" in problems
    assert "property 'description' was removed" in problems


def _write_v1_with_examples(tmp_path: Path, examples: list[dict[str, Any]]) -> None:
    export_schemas([_v1()], tmp_path)
    path = schema_path(tmp_path, TOPIC, 1)
    schema = json.loads(path.read_text(encoding="utf-8"))
    schema["examples"] = examples
    path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_version_bump_with_upcaster_passes_and_checks_v1_examples(tmp_path: Path) -> None:
    _write_v1_with_examples(tmp_path, [{"title": "a"}, {"title": "b", "author": None}])

    class Changed(DomainEvent):  # v2: title -> name (incompatible: bumped)
        TOPIC = "estest.Card.Changed"
        class_version = 2
        PERSONAL_FIELDS = ("author",)
        name: str
        author: str | None = None

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            data["name"] = data.pop("title")
            return data

    problems = check_schemas([Changed], tmp_path)
    assert problems == [f"{TOPIC}: no schema file for v2 (run `tgzr.orgs.org schemas export`)"]
    export_schemas([Changed], tmp_path)
    assert check_schemas([Changed], tmp_path) == []
    assert json.loads(schema_path(tmp_path, TOPIC, 1).read_text(encoding="utf-8"))["examples"]  # history kept


def test_v1_examples_that_do_not_upcast_fail(tmp_path: Path) -> None:
    _write_v1_with_examples(tmp_path, [{"title": "a"}])

    class Changed(DomainEvent):
        TOPIC = "estest.Card.Changed"
        class_version = 2
        name: str
        author: str | None = None

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            return data  # forgot to rename title

    export_schemas([Changed], tmp_path)
    (problem,) = check_schemas([Changed], tmp_path)
    assert "v1 example 0 does not upcast to a valid v2" in problem


def test_missing_old_version_file(tmp_path: Path) -> None:
    class Changed(DomainEvent):
        TOPIC = "estest.Card.Changed"
        class_version = 2
        name: str

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            return data

    export_schemas([Changed], tmp_path)
    (problem,) = check_schemas([Changed], tmp_path)
    assert "no schema file for v1" in problem and "git history" in problem
