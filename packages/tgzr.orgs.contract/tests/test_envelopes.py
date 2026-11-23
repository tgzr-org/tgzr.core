"""Command and query envelopes and the header names (V3-D9)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from tgzr.orgs.contract import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    LAST_EVENT_ID,
    CommandEnvelope,
    CommandResult,
    QueryEnvelope,
    QueryResponse,
)


def test_header_names():
    assert IDEMPOTENCY_KEY_HEADER == "Idempotency-Key"
    assert IDEMPOTENT_REPLAYED_HEADER == "Idempotent-Replayed"
    assert LAST_EVENT_ID == "Last-Event-ID"


def test_command_envelope_round_trip():
    env = CommandEnvelope(command="tasks.Task.assign", aggregate_id="8c0e", expected_version=4, payload={"p": 1})
    again = CommandEnvelope.model_validate_json(env.model_dump_json())
    assert again == env
    assert env.stream_type == "tasks.Task"
    assert env.command_name == "assign"


def test_command_envelope_defaults_and_forbids_unknown_fields():
    env = CommandEnvelope.model_validate({"command": "tasks.Task.create"})
    assert env.aggregate_id is None and env.expected_version is None and env.payload == {}
    with pytest.raises(ValidationError):
        CommandEnvelope.model_validate({"command": "tasks.Task.create", "payloda": {}})


@pytest.mark.parametrize("name", ["tasks.assign", "tasks..x", "tasks.Task.", "1tasks.Task.x", "tasks Task x"])
def test_command_envelope_rejects_bad_names(name: str):
    with pytest.raises(ValidationError):
        CommandEnvelope(command=name)


def test_command_result_round_trip_and_ignores_new_fields():
    res = CommandResult(command_id="c1", aggregate_id="a1", position=1287, events=["e1", "e2"])
    assert res.replayed is False
    data = res.model_dump(mode="json") | {"future_field": 1}
    assert CommandResult.model_validate(data) == res


def test_query_envelope_round_trip():
    env = QueryEnvelope(query="tasks.board", params={"assignee": None}, min_position=1287)
    assert QueryEnvelope.model_validate_json(env.model_dump_json()) == env
    assert env.namespace == "tasks"
    assert QueryEnvelope(query="tasks.board").params == {}
    with pytest.raises(ValidationError):
        QueryEnvelope(query="board")
    with pytest.raises(ValidationError):
        QueryEnvelope(query="tasks.board", min_position=-1)


def test_query_response_round_trip():
    resp = QueryResponse(position=12, result=[{"id": "a"}])
    assert QueryResponse.model_validate_json(resp.model_dump_json()) == resp
