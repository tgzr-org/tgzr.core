"""Typed command and query handles (V3-D10)."""

from __future__ import annotations

import subprocess
import sys
from datetime import date

import pytest
from pydantic import BaseModel, Field, ValidationError
from tgzr.orgs.contract import (
    CommandEnvelope,
    CommandRef,
    NoParams,
    NoPayload,
    QueryEnvelope,
    QueryRef,
)


class OpenTicket(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    due: date | None = None


class TicketFilter(BaseModel):
    assignee: str | None = None


class TicketRow(BaseModel):
    id: str
    subject: str


open_ticket = CommandRef[OpenTicket]("tickets.Ticket.open", creates=True)
close_ticket = CommandRef[NoPayload]("tickets.Ticket.close")
open_tickets = QueryRef[TicketFilter, list[TicketRow]]("tickets.open_tickets")


def test_command_ref_generic_extraction():
    assert open_ticket.payload_model is OpenTicket
    assert close_ticket.payload_model is NoPayload
    assert isinstance(open_ticket, CommandRef)
    assert open_ticket.creates is True and close_ticket.creates is False


def test_command_ref_names():
    assert open_ticket.name == "tickets.Ticket.open"
    assert open_ticket.stream_type == "tickets.Ticket"
    assert open_ticket.command_name == "open"
    assert open_ticket.namespace == "tickets"
    deep = CommandRef[NoPayload]("acme.vfx.Shot.publish")
    assert (deep.namespace, deep.stream_type, deep.command_name) == ("acme.vfx", "acme.vfx.Shot", "publish")


def test_specialization_is_cached_and_refs_compare():
    assert CommandRef[OpenTicket] is CommandRef[OpenTicket]
    assert QueryRef[TicketFilter, list[TicketRow]] is QueryRef[TicketFilter, list[TicketRow]]
    assert CommandRef[OpenTicket]("tickets.Ticket.open", creates=True) == open_ticket
    assert CommandRef[NoPayload]("tickets.Ticket.open", creates=True) != open_ticket
    assert len({open_ticket, CommandRef[OpenTicket]("tickets.Ticket.open", creates=True)}) == 1
    assert repr(open_ticket) == "CommandRef[OpenTicket]('tickets.Ticket.open', creates=True)"
    assert repr(open_tickets) == "QueryRef[TicketFilter, list[TicketRow]]('tickets.open_tickets')"


def test_command_envelope_validates_and_dumps_json():
    env = open_ticket.envelope(OpenTicket(subject="Leak", due=date(2026, 12, 1)))
    assert env == CommandEnvelope(command="tickets.Ticket.open", payload={"subject": "Leak", "due": "2026-12-01"})
    from_dict = open_ticket.envelope({"subject": "Leak"})
    assert from_dict.payload == {"subject": "Leak", "due": None}
    closing = close_ticket.envelope(NoPayload(), aggregate_id="t1", expected_version=3)
    assert (closing.aggregate_id, closing.expected_version, closing.payload) == ("t1", 3, {})


def test_command_envelope_refuses_bad_payloads():
    with pytest.raises(ValidationError):
        open_ticket.envelope({"subject": ""})
    with pytest.raises(ValidationError):
        open_ticket.envelope(TicketRow(id="x", subject="y"))  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        close_ticket.envelope({"extra": 1}, aggregate_id="t1")


def test_non_creating_command_needs_an_aggregate_id():
    with pytest.raises(ValueError, match="pass aggregate_id="):
        close_ticket.envelope(NoPayload())


def test_query_ref_generic_extraction_and_envelope():
    assert open_tickets.params_model is TicketFilter
    assert open_tickets.result_model == list[TicketRow]
    assert open_tickets.namespace == "tickets"
    assert open_tickets.query_name == "open_tickets"
    env = open_tickets.envelope(TicketFilter(assignee="bob"), min_position=12)
    assert env == QueryEnvelope(query="tickets.open_tickets", params={"assignee": "bob"}, min_position=12)
    with pytest.raises(ValidationError):
        open_tickets.envelope({"assignee": 3})


def test_parse_result_for_list_models():
    rows = open_tickets.parse_result([{"id": "1", "subject": "Leak"}, {"id": "2", "subject": "Noise"}])
    assert rows == [TicketRow(id="1", subject="Leak"), TicketRow(id="2", subject="Noise")]
    with pytest.raises(ValidationError):
        open_tickets.parse_result([{"id": "1"}])
    counts = QueryRef[NoParams, dict[str, int]]("tickets.counts")
    assert counts.parse_result({"open": "3"}) == {"open": 3}
    assert counts.envelope(NoParams()).params == {}


@pytest.mark.parametrize("name", ["tickets.open", "tickets", "tickets..Ticket.open", "tickets.Ticket.open!", ""])
def test_command_name_validation(name: str):
    with pytest.raises(ValueError, match="<ns>.<Aggregate>.<command>"):
        CommandRef[NoPayload](name)


@pytest.mark.parametrize("name", ["tickets", "tickets.", ".open", "tickets/open", "tickets open"])
def test_query_name_validation(name: str):
    with pytest.raises(ValueError, match="<ns>.<name>"):
        QueryRef[NoParams, int](name)


def test_type_argument_errors():
    with pytest.raises(TypeError, match="has no payload model"):
        CommandRef("tickets.Ticket.open")
    with pytest.raises(TypeError, match="has no models"):
        QueryRef("tickets.open_tickets")
    with pytest.raises(TypeError, match="pydantic BaseModel subclass"):
        CommandRef[int]  # type: ignore[type-var]
    with pytest.raises(TypeError, match="two type arguments"):
        QueryRef[TicketFilter]  # type: ignore[misc]
    with pytest.raises(TypeError, match="already has"):
        CommandRef[OpenTicket][OpenTicket]  # type: ignore[misc]


def test_subclass_of_a_specialized_ref_keeps_its_model():
    class OpenRef(CommandRef[OpenTicket]):
        pass

    assert OpenRef("tickets.Ticket.open").payload_model is OpenTicket


def test_contract_imports_without_server_dependencies():
    code = (
        "import sys; import tgzr.orgs.contract; "
        "assert 'sqlalchemy' not in sys.modules and 'fastapi' not in sys.modules, "
        "sorted(m for m in sys.modules if m.split('.')[0] in ('sqlalchemy', 'fastapi'))"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
