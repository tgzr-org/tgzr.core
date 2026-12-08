"""Stored events as CloudEvents 1.0 (V3-D11, api.md "CloudEvents")."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import pytest
from tgzr.orgs.contract import StoredEvent, from_cloudevent, is_own_event, to_cloudevent

ORG = "https://acme.tgzr.net"
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def _event(**changes: object) -> StoredEvent:
    base: dict[str, object] = dict(
        position=1288,
        event_id="ev-1",
        stream_type="tasks.Task",
        stream_id="8c0e",
        stream_version=5,
        event_type="tasks.Task.Assigned",
        schema_version=2,
        occurred_at=datetime(2026, 11, 23, 10, 30, 1, 123456, tzinfo=timezone.utc),
        actor="user:alice",
        app="manage",
        module="tasks",
        command_id="cmd-1",
        correlation_id="corr-1",
        causation_id="cause-1",
        access_object="entity:8c0e",
        traceparent=TRACEPARENT,
        data={"person_id": "p1", "nested": {"a": [1, 2]}},
    )
    base.update(changes)
    return StoredEvent.model_validate(base)


def test_attributes():
    ce = to_cloudevent(_event(), ORG + "/")
    assert ce["specversion"] == "1.0"
    assert ce["id"] == "ev-1"
    assert ce["source"] == f"{ORG}/streams/tasks.Task/8c0e"
    assert ce["type"] == "tasks.Task.Assigned"
    assert ce["subject"] == "entity:8c0e"
    assert ce["time"] == "2026-11-23T10:30:01.123456+00:00"
    assert ce["datacontenttype"] == "application/json"
    assert ce["dataschema"] == f"{ORG}/schemas/tasks.Task.Assigned/v2"
    assert ce["tgzrposition"] == 1288
    assert ce["traceparent"] == TRACEPARENT
    assert ce["tgzrcorrelation"] == "corr-1"
    assert ce["tgzrcausation"] == "cause-1"
    assert ce["data"] == {"person_id": "p1", "nested": {"a": [1, 2]}}


def test_extension_names_follow_the_spec():
    required = {"specversion", "id", "source", "type"}
    optional = {"subject", "time", "datacontenttype", "dataschema", "data"}
    for name in set(to_cloudevent(_event(), ORG)) - required - optional:
        assert re.fullmatch(r"[a-z0-9]{1,20}", name), name


def test_round_trip_is_lossless_through_json():
    ev = _event()
    ce = json.loads(json.dumps(to_cloudevent(ev, ORG)))
    back = from_cloudevent(ce)
    assert back == ev
    assert back.traceparent == TRACEPARENT
    assert back.correlation_id == "corr-1"


def test_a_utc_time_written_with_z_is_read_on_every_python():
    ce = to_cloudevent(_event(), ORG) | {"time": "2026-11-23T10:30:01.123456Z"}
    assert from_cloudevent(ce).occurred_at == _event().occurred_at


def test_round_trip_with_empty_optionals_and_odd_stream_ids():
    ev = _event(
        app="",
        command_id=None,
        correlation_id=None,
        causation_id=None,
        traceparent=None,
        stream_id="a/b c?d%",
        access_object="org:self",
        data={},
    )
    ce = to_cloudevent(ev, ORG)
    for absent in ("traceparent", "tgzrcorrelation", "tgzrcausation", "tgzrcommand", "tgzrapp"):
        assert absent not in ce
    assert ce["source"].count("/streams/") == 1
    assert from_cloudevent(ce) == ev


def test_from_cloudevent_names_what_is_missing():
    ce = to_cloudevent(_event(), ORG)
    del ce["tgzrposition"]
    with pytest.raises(ValueError, match="tgzrposition"):
        from_cloudevent(ce)
    with pytest.raises(ValueError, match="specversion"):
        from_cloudevent(to_cloudevent(_event(), ORG) | {"specversion": "0.3"})
    with pytest.raises(ValueError, match="source"):
        from_cloudevent(to_cloudevent(_event(), ORG) | {"source": "https://elsewhere/x"})


def test_is_own_event():
    ce = to_cloudevent(_event(), ORG)
    assert is_own_event(ce, ORG)
    assert is_own_event(ce, ORG + "/")
    assert not is_own_event(ce, "https://acme.tgzr.net.evil")
    assert not is_own_event(ce, "https://other.tgzr.net")
    assert not is_own_event({"source": None}, ORG)
