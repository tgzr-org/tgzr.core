# tgzr.orgs.contract

The light contract of tgzr orgs (V3-D10): importable without the org server. It imports
only pydantic and the standard library, so it runs inside DCCs (Blender, Maya...), NiceApps,
reactors and module contracts.

## Events (`events.py`)

- `DomainEvent` (alias `EventModel`): the base class of every event type (pydantic, frozen; `TOPIC`, `class_version`, `PERSONAL_FIELDS`, `DATA_SUBJECT`).
- `StoredEvent`: an event read back from the log.
- `upcast()`, `upcasters_of()`: bring stored data to the current `class_version`.

## Envelopes (`envelopes.py`)

The bodies of the org API (V3-D9):

- `CommandEnvelope(command, aggregate_id, expected_version, payload)` for `POST /commands`, answered by `CommandResult(command_id, aggregate_id, position, events, replayed)`.
- `QueryEnvelope(query, params, min_position)` for `POST /queries`, answered by `QueryResponse(position, result)`.
- Header names: `IDEMPOTENCY_KEY_HEADER`, `IDEMPOTENT_REPLAYED_HEADER`, `LAST_EVENT_ID`, `TRACEPARENT_HEADER`.

Requests forbid unknown fields; responses ignore them, so older clients keep working.

## Problems (`problems.py`)

Every error is an RFC 9457 `application/problem+json` document (`PROBLEM_MEDIA_TYPE`):

```python
from tgzr.orgs.contract import Problem, ProblemCode, ProblemError

problem = Problem.of("permission_denied", "tasks:write is needed on entity:8c0e", permission="tasks:write")
problem.type  # "https://tgzr.net/problems/permission_denied"
problem.status  # 403, the default status of the code
problem.code  # "permission_denied"
raise ProblemError(problem)  # str(error) is the detail, written for a person
```

`ProblemCode` lists the stable codes, each with a `default_title` and `default_status`.

## Typed handles (`refs.py`)

A module's `contract.py` declares its commands and queries:

```python
from pydantic import BaseModel
from tgzr.orgs.contract import CommandRef, NoPayload, QueryRef


class OpenTicket(BaseModel):
    subject: str


class TicketFilter(BaseModel):
    assignee: str | None = None


class TicketRow(BaseModel):
    id: str
    subject: str


open_ticket = CommandRef[OpenTicket]("tickets.Ticket.open", creates=True)
close_ticket = CommandRef[NoPayload]("tickets.Ticket.close")
open_tickets = QueryRef[TicketFilter, list[TicketRow]]("tickets.open_tickets")

open_ticket.envelope(OpenTicket(subject="Leak"))  # CommandEnvelope, payload validated
close_ticket.envelope(NoPayload(), aggregate_id="t1")  # non-creating commands need an id
open_tickets.parse_result([{"id": "1", "subject": "Leak"}])  # -> list[TicketRow]
```

Command names are `<ns>.<Aggregate>.<command>` (`.stream_type`, `.command_name`, `.namespace`),
query names `<ns>.<name>` (`.namespace`). `CommandRef[Model]` returns a cached subclass that
stores the model, so `.payload_model`, `.params_model` and `.result_model` are always known.

## CloudEvents (`cloudevents.py`)

`to_cloudevent(stored_event, org_url)` and `from_cloudevent(ce)` convert between stored events
and CloudEvents 1.0 in structured JSON mode, losslessly. `is_own_event(ce, org_url)` tells a
bridge whether an event is its own echo. The module docstring documents the attribute mapping,
including the extensions `tgzrposition`, `tgzrstreamversion`, `tgzrcorrelation`,
`tgzrcausation`, `tgzrcommand`, `tgzractor`, `tgzrmodule` and `tgzrapp`.

## Checks

- Tests: `uv run pytest packages/tgzr.orgs.contract` from the repository root.
- `uv run python tools/check_contracts.py` installs this package and every module contract in a
  clean venv without `tgzr.orgs.org` and imports them (`tgzr.tools.devops ci contracts`).
