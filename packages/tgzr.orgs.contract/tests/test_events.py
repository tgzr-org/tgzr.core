"""The light contract's event types (V3-D8, V3-D10)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError
from tgzr.orgs.contract import DomainEvent, StoredEvent, upcast, upcasters_of


class Assigned(DomainEvent):
    TOPIC = "contracttest.Task.Assigned"
    assignee: str


class Mentioned(DomainEvent):
    TOPIC = "contracttest.Note.Mentioned"
    PERSONAL_FIELDS = ("who_name",)
    DATA_SUBJECT = "who"
    who: str | None
    who_name: str


class Renamed(DomainEvent):
    """v3: v1 had ``name``, v2 ``title``, v3 adds ``lang``."""

    TOPIC = "contracttest.Task.Renamed"
    class_version = 3
    title: str
    lang: str

    @staticmethod
    def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
        return {"title": data["name"]}

    @staticmethod
    def upcast_v2_v3(data: dict[str, Any]) -> None:
        data["lang"] = "en"  # V2 style: mutates and returns None


def test_domain_events_are_frozen_and_strict() -> None:
    ev = Assigned(assignee="bob")
    with pytest.raises(ValidationError):
        ev.assignee = "carol"  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(ValidationError):
        Assigned(assignee="bob", extra=1)  # pyright: ignore[reportCallIssue]
    assert Assigned.class_version == 1 and Assigned.PERSONAL_FIELDS == () and Assigned.DATA_SUBJECT is None
    assert ev.model_dump(mode="json") == {"assignee": "bob"}


def test_subject_of() -> None:
    assert Assigned.subject_of({"assignee": "x"}, "stream-1") == "stream-1"
    assert Mentioned.subject_of({"who": "p-1", "who_name": "n"}, "stream-1") == "p-1"
    with pytest.raises(ValueError, match="DATA_SUBJECT field 'who' is empty"):
        Mentioned.subject_of({"who": None, "who_name": "n"}, "stream-1")

    class V2Style(DomainEvent):
        TOPIC = "contracttest.X.Y"
        DATA_SUBJECT = "originator_id"

    assert V2Style.subject_of({}, "s") == "s"


def test_upcast_step_by_step() -> None:
    v1 = {"name": "old"}
    assert upcast(Renamed, v1, 1) == {"title": "old", "lang": "en"}
    assert v1 == {"name": "old"}  # the stored dict is not mutated
    assert upcast(Renamed, {"title": "t"}, 2) == {"title": "t", "lang": "en"}
    assert upcast(Renamed, {"title": "t", "lang": "fr"}, 3) == {"title": "t", "lang": "fr"}
    assert Renamed.model_validate(upcast(Renamed, v1, 1)).title == "old"
    assert len(upcasters_of(Renamed)) == 2 and upcasters_of(Assigned) == []


def test_newer_stored_version_is_refused() -> None:
    with pytest.raises(ValueError, match="newer than the code's 1; upgrade the module"):
        upcast(Assigned, {"assignee": "x"}, 2)


def test_missing_upcaster() -> None:
    class Gap(DomainEvent):
        TOPIC = "contracttest.Gap.Happened"
        class_version = 3
        a: int

        @staticmethod
        def upcast_v1_v2(data: dict[str, Any]) -> dict[str, Any]:
            return data

    with pytest.raises(TypeError, match="needs upcast_v2_v3"):
        upcasters_of(Gap)
    with pytest.raises(TypeError, match="missing upcast_v2_v3"):
        upcast(Gap, {"a": 1}, 1)


def _stored(**overrides: Any) -> StoredEvent:
    values: dict[str, Any] = {
        "position": 7,
        "event_id": "0192f0c4-0000-7000-8000-000000000000",
        "stream_type": "contracttest.Task",
        "stream_id": "t-1",
        "stream_version": 3,
        "event_type": Assigned.TOPIC,
        "schema_version": 1,
        "occurred_at": datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc),
        "actor": "https://idp|alice",
        "module": "contracttest",
        "data": {"assignee": "bob"},
    }
    values.update(overrides)
    return StoredEvent(**values)


def test_stored_event_defaults_and_aliases() -> None:
    ev = _stored()
    assert ev.app == "" and ev.access_object == "org:self"
    assert ev.command_id is None and ev.correlation_id is None and ev.causation_id is None
    assert ev.traceparent is None
    assert ev.aggregate_type == "contracttest.Task"
    assert ev.aggregate_id == "t-1"
    assert ev.aggregate_version == 3
    assert ev.timestamp == ev.occurred_at
    with pytest.raises(ValidationError):
        ev.position = 8  # pyright: ignore[reportAttributeAccessIssue]


def test_stored_event_json_round_trip() -> None:
    ev = _stored(traceparent="00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01")
    again = StoredEvent.model_validate_json(ev.model_dump_json())
    assert again == ev and again.occurred_at.tzinfo is not None
