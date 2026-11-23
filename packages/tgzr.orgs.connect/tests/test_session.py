"""OrgSession: envelopes, headers, problems, re-authentication and retries."""

from __future__ import annotations

import httpx
import pytest
from cn_fakes import ORG, CountingTokens, Recorder, problem, stored_event
from pydantic import BaseModel, Field, ValidationError
from tgzr.orgs.connect import OrgSession, StaticToken, idempotency_key_for
from tgzr.orgs.contract import CommandRef, NoPayload, ProblemCode, ProblemError, QueryRef


class OpenTicket(BaseModel):
    subject: str = Field(min_length=1)


class TicketFilter(BaseModel):
    status: str = "open"


class TicketRow(BaseModel):
    id: str
    subject: str


open_ticket = CommandRef[OpenTicket]("tickets.Ticket.open", creates=True)
close_ticket = CommandRef[NoPayload]("tickets.Ticket.close")
open_tickets = QueryRef[TicketFilter, list[TicketRow]]("tickets.open_tickets")

RESULT = {"command_id": "c-1", "aggregate_id": "t-1", "position": 12, "events": ["e-1"], "replayed": False}


def session_for(recorder: Recorder, tokens=None, **kw) -> OrgSession:
    return OrgSession(ORG, tokens or StaticToken("tok"), recorder.client(), backoff=0, **kw)


def ok(json=None, **kw) -> httpx.Response:
    return httpx.Response(200, json=RESULT if json is None else json, **kw)


# -- commands -----------------------------------------------------------------


def test_command_sends_the_envelope_and_headers():
    rec = Recorder(lambda req, i: ok())
    result = session_for(rec).command(open_ticket, OpenTicket(subject="Fix the build"), idempotency_key="k-1")

    req = rec.requests[0]
    assert req.method == "POST" and str(req.url) == f"{ORG}/commands"
    assert rec.body() == {"command": "tickets.Ticket.open", "payload": {"subject": "Fix the build"}}
    assert req.headers["Idempotency-Key"] == "k-1"
    assert req.headers["Authorization"] == "Bearer tok"
    assert req.headers["User-Agent"].startswith("tgzr.orgs.connect/")
    assert result.aggregate_id == "t-1" and result.position == 12 and not result.replayed


def test_command_with_aggregate_and_expected_version_and_no_key():
    rec = Recorder(lambda req, i: ok())
    session_for(rec).command(close_ticket, NoPayload(), aggregate_id="t-1", expected_version=3)
    assert rec.body() == {
        "command": "tickets.Ticket.close",
        "aggregate_id": "t-1",
        "expected_version": 3,
        "payload": {},
    }
    assert "Idempotency-Key" not in rec.requests[0].headers


def test_command_by_name_with_a_dict_payload():
    rec = Recorder(lambda req, i: ok())
    session_for(rec).command("tickets.Ticket.open", {"subject": "x"})
    assert rec.body() == {"command": "tickets.Ticket.open", "payload": {"subject": "x"}}


def test_payload_and_aggregate_are_checked_before_sending():
    rec = Recorder(lambda req, i: ok())
    session = session_for(rec)
    with pytest.raises(ValidationError):
        session.command(open_ticket, {"subject": ""})
    with pytest.raises(ValueError, match="aggregate_id"):
        session.command(close_ticket, NoPayload())
    assert rec.requests == []


def test_replay_flag_comes_from_the_header_too():
    rec = Recorder(lambda req, i: ok(headers={"Idempotent-Replayed": "true"}))
    assert session_for(rec).command(open_ticket, {"subject": "x"}, idempotency_key="k").replayed is True


def test_traceparent_is_sent_when_a_span_is_current():
    trace = pytest.importorskip("opentelemetry.trace")
    rec = Recorder(lambda req, i: ok())
    ctx = trace.SpanContext(
        trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736,
        span_id=0x00F067AA0BA902B7,
        is_remote=False,
        trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
    )
    with trace.use_span(trace.NonRecordingSpan(ctx)):
        session_for(rec).command(open_ticket, {"subject": "x"})
    assert rec.requests[0].headers["traceparent"] == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def test_no_traceparent_without_a_span():
    rec = Recorder(lambda req, i: ok())
    session_for(rec).command(open_ticket, {"subject": "x"})
    assert "traceparent" not in rec.requests[0].headers


# -- errors -------------------------------------------------------------------


def test_a_problem_document_raises_problem_error():
    rec = Recorder(
        lambda req, i: problem(
            "permission_denied", 403, "tickets:write is needed on entity:8c0e", permission="tickets:write"
        )
    )
    with pytest.raises(ProblemError) as err:
        session_for(rec).command(open_ticket, {"subject": "x"}, idempotency_key="k")
    assert err.value.code == ProblemCode.PERMISSION_DENIED
    assert err.value.status == 403
    assert str(err.value) == "tickets:write is needed on entity:8c0e"
    assert err.value.problem.get("permission") == "tickets:write"
    assert len(rec.requests) == 1  # a 403 is not retried, even with a key


def test_an_error_without_a_problem_document_still_raises_problem_error():
    rec = Recorder(lambda req, i: httpx.Response(404, text="no such route"))
    with pytest.raises(ProblemError) as err:
        session_for(rec).info()
    assert err.value.code == "not_found" and err.value.status == 404
    assert "no such route" in str(err.value)


def test_401_invalidates_the_token_once_and_retries():
    tokens = CountingTokens()
    rec = Recorder(lambda req, i: problem("unauthenticated", 401, "expired") if i == 0 else ok())
    result = session_for(rec, tokens).command(open_ticket, {"subject": "x"})
    assert result.position == 12
    assert tokens.invalidations == 1
    assert [r.headers["Authorization"] for r in rec.requests] == ["Bearer token-1", "Bearer token-2"]


def test_a_second_401_is_final():
    tokens = CountingTokens()
    rec = Recorder(lambda req, i: problem("unauthenticated", 401, "not a member token"))
    with pytest.raises(ProblemError) as err:
        session_for(rec, tokens).me()
    assert err.value.code == "unauthenticated"
    assert tokens.invalidations == 1 and len(rec.requests) == 2


# -- retries ------------------------------------------------------------------


def flaky(failures: int, then: httpx.Response):
    def respond(req: httpx.Request, i: int) -> httpx.Response:
        if i < failures:
            raise httpx.ReadError("connection reset", request=req)
        return then

    return respond


def test_network_errors_are_retried_when_a_key_is_set():
    rec = Recorder(flaky(2, ok()))
    result = session_for(rec).command(open_ticket, {"subject": "x"}, idempotency_key="k-7")
    assert result.command_id == "c-1"
    assert len(rec.requests) == 3
    assert {r.headers["Idempotency-Key"] for r in rec.requests} == {"k-7"}


def test_network_errors_are_not_retried_without_a_key():
    rec = Recorder(flaky(1, ok()))
    with pytest.raises(httpx.ReadError) as err:
        session_for(rec).command(open_ticket, {"subject": "x"})
    assert len(rec.requests) == 1
    assert any("idempotency_key" in note for note in err.value.__notes__)


def test_retries_are_bounded():
    rec = Recorder(flaky(10, ok()))
    with pytest.raises(httpx.ReadError):
        session_for(rec, retries=2).command(open_ticket, {"subject": "x"}, idempotency_key="k")
    assert len(rec.requests) == 3


def test_queries_and_reads_are_always_retried():
    rec = Recorder(flaky(1, ok(json={"position": 3, "result": []})))
    assert session_for(rec).query("tickets.open_tickets") == []
    rec = Recorder(flaky(1, ok(json={"name": "acme"})))
    assert session_for(rec).info() == {"name": "acme"}


def test_projection_lagging_is_retried_for_a_query():
    lagging = problem("projection_lagging", 503, "tickets.board is at 10, waiting for 12")
    lagging.headers["Retry-After"] = "0"
    rec = Recorder(lambda req, i: lagging if i == 0 else ok(json={"position": 12, "result": []}))
    assert session_for(rec).query_response("tickets.open_tickets", min_position=12).position == 12
    assert rec.body(0)["min_position"] == 12 and len(rec.requests) == 2


def test_a_503_is_not_retried_for_a_command_without_key():
    rec = Recorder(lambda req, i: problem("projection_rebuilding", 503, "rebuilding"))
    with pytest.raises(ProblemError):
        session_for(rec).command(open_ticket, {"subject": "x"})
    assert len(rec.requests) == 1


# -- queries and reads ----------------------------------------------------------


def test_a_typed_query_parses_its_result():
    rows = [{"id": "t-1", "subject": "a"}, {"id": "t-2", "subject": "b"}]
    rec = Recorder(lambda req, i: ok(json={"position": 41, "result": rows}))
    session = session_for(rec)

    result = session.query(open_tickets, TicketFilter(status="closed"))
    assert result == [TicketRow(id="t-1", subject="a"), TicketRow(id="t-2", subject="b")]
    assert rec.body() == {"query": "tickets.open_tickets", "params": {"status": "closed"}}

    answer = session.query_response(open_tickets, min_position=40)
    assert answer.position == 41 and answer.result[0].id == "t-1"
    assert rec.body() == {"query": "tickets.open_tickets", "params": {"status": "open"}, "min_position": 40}

    assert session.query("tickets.open_tickets", {"status": "open"}) == rows  # by name: raw JSON


def test_events_pages_with_repeated_filters():
    rec = Recorder(lambda req, i: ok(json=[stored_event(5), stored_event(7)]))
    events = session_for(rec).events(after=4, limit=2, event_types=["a.B.C", "a.B.D"], access_objects=["org:self"])
    assert [e.position for e in events] == [5, 7] and events[0].event_type == "tickets.Ticket.Opened"
    url = rec.requests[0].url
    assert url.path == "/events"
    assert url.params.multi_items() == [
        ("after", "4"),
        ("limit", "2"),
        ("event_types", "a.B.C"),
        ("event_types", "a.B.D"),
        ("access_objects", "org:self"),
    ]


def test_page_info_and_me():
    answers = {"/pages/tickets/board": {"type": "column"}, "/info": {"id": "o-1"}, "/me": {"kind": "service"}}
    rec = Recorder(lambda req, i: ok(json=answers[req.url.path]))
    session = session_for(rec)
    assert session.page("tickets", "board") == {"type": "column"}
    assert session.info() == {"id": "o-1"}
    assert session.me() == {"kind": "service"}


# -- idempotency keys -------------------------------------------------------------


def test_idempotency_keys_are_deterministic():
    key = idempotency_key_for("thumbnailer", "ev-1")
    assert key == idempotency_key_for("thumbnailer", "ev-1")
    assert len(key) == 64 and int(key, 16) >= 0
    assert key != idempotency_key_for("thumbnailer", "ev-2")
    assert idempotency_key_for("a", "bc") != idempotency_key_for("ab", "c")
    assert idempotency_key_for("n", 1) == idempotency_key_for("n", "1")
    with pytest.raises(ValueError):
        idempotency_key_for()
