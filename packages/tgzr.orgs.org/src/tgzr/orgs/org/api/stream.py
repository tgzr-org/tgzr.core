"""``GET /events/stream``: Server-Sent Events subscriptions (V3-D11, api.md).

::

    id: 1288
    event: tasks.Task.Assigned
    data: {"event_id": "...", "stream_type": "tasks.Task", ..., "data": {...}}

    : checkpoint 1300

- **Resume** with the standard ``Last-Event-ID`` header (a position); ``after=``
  is accepted for the first connection. With neither, the stream starts at
  the current head (live events only).
- **Access:** only events the principal may read are sent (:mod:`.access`).
- **Checkpoint comments** (``: checkpoint N``) let a client advance past
  events it may not see, and keep the connection alive while idle.
- **Token expiry:** the stream ends when the token expires; the client
  reconnects with a fresh token and ``Last-Event-ID``. The principal is
  re-checked periodically, so a suspended member or removed service stops
  receiving events.

The reading loop runs in a worker thread and wakes on the store's notifier:
an idle subscription costs no polling.
"""

import functools
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

import anyio
from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import StreamingResponse
from opentelemetry import metrics
from tgzr.orgs.contract import ProblemCode, ProblemError
from tgzr.orgs.eventstore import EventFilter, StoredEvent
from tgzr.orgs.org.api.access import read_scope, split_csv
from tgzr.orgs.org.auth import AuthError, Forbidden, Principal
from tgzr.orgs.org.members import MemberRecord

CHECKPOINT_EVERY = 15.0  # seconds between keep-alive checkpoints while idle
RECHECK_EVERY = 30.0  # re-authenticate the token this often
BATCH = 200

_connections = 0


def _observe(_options: Any) -> list[metrics.Observation]:
    return [metrics.Observation(_connections)]


metrics.get_meter("tgzr.orgs.org").create_observable_gauge("tgzr.sse.connections", callbacks=[_observe])


def event_frame(ev: StoredEvent) -> str:
    data = ev.model_dump(mode="json")
    return f"id: {ev.position}\nevent: {ev.event_type}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def add_stream_route(app: FastAPI, org: Any, authenticate: Any) -> None:
    @app.get(
        "/events/stream",
        tags=["org"],
        operation_id="events_stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    def events_stream(
        request: Request,
        principal: Annotated[Principal, authenticate],
        event_types: Annotated[list[str] | None, Query()] = None,
        stream_types: Annotated[list[str] | None, Query()] = None,
        stream_ids: Annotated[list[str] | None, Query()] = None,
        access_objects: Annotated[list[str] | None, Query()] = None,
        after: Annotated[int | None, Query(ge=0)] = None,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    ) -> StreamingResponse:
        """Subscribe to the log (SSE). Resume with ``Last-Event-ID``."""
        requested = EventFilter.of(
            event_types=split_csv(event_types),
            stream_types=split_csv(stream_types),
            stream_ids=split_csv(stream_ids),
            access_objects=split_csv(access_objects),
        )
        if last_event_id is not None:
            try:
                start = int(last_event_id)
            except ValueError as e:
                raise ProblemError.of(ProblemCode.VALIDATION, "Last-Event-ID must be a log position") from e
        elif after is not None:
            start = after
        else:
            start = org.store.max_position()
        token = request.headers.get("authorization", "")[7:]
        expires = float(principal.claims.get("exp", 0)) or None
        scope = read_scope(org, principal, requested)

        def member_of(p: Principal) -> MemberRecord | None:
            return org.member_book.by_identity(p.issuer, p.subject) if p.kind == "user" else None

        async def frames() -> AsyncIterator[str]:
            global _connections
            _connections += 1
            position = start
            last_frame = time.monotonic()
            last_check = time.monotonic()
            p = principal
            current = scope
            links_epoch = org.link_book.epoch
            member = member_of(p)
            try:
                yield f": stream from {position}\n\n"
                while True:
                    if await request.is_disconnected() or org.stopping.is_set():
                        return  # the client left, or the org is stopping (the client resumes later)
                    if expires is not None and time.time() >= expires:
                        yield "event: tgzr.token_expired\ndata: {}\n\n"
                        return
                    # A link change (a revocation) or a change of this member (a removal, a suspension)
                    # re-checks at once; anything else at least every RECHECK_EVERY seconds.
                    member_now = member_of(p)
                    relinked = org.link_book.epoch != links_epoch or member_now != member
                    if (relinked or time.monotonic() - last_check >= RECHECK_EVERY) and token:
                        links_epoch, member = org.link_book.epoch, member_now
                        try:
                            p = await anyio.to_thread.run_sync(org.authenticator.authenticate, token)
                        except (AuthError, Forbidden):
                            yield "event: tgzr.access_revoked\ndata: {}\n\n"
                            return
                        current = read_scope(org, p, requested)
                        last_check = time.monotonic()
                    head = org.store.notifier.known
                    if current is None:
                        events: list[StoredEvent] = []
                    else:
                        read = functools.partial(org.store.read, after=position, limit=BATCH, filter=current.filter)
                        events = await anyio.to_thread.run_sync(read)
                    for ev in events:
                        if current is not None and current.allows(ev):
                            yield event_frame(ev)
                            last_frame = time.monotonic()
                        position = ev.position
                    if len(events) == BATCH:
                        continue
                    if head > position:
                        # Everything up to the head was read: tell the client.
                        position = head
                        yield f": checkpoint {position}\n\n"
                        last_frame = time.monotonic()
                    elif time.monotonic() - last_frame >= CHECKPOINT_EVERY:
                        yield f": checkpoint {position}\n\n"
                        last_frame = time.monotonic()
                    await anyio.to_thread.run_sync(org.store.wait_for_new, position, 1.0)
            finally:
                _connections -= 1

        return StreamingResponse(
            frames(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
