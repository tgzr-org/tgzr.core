"""A fake org behind ``httpx.MockTransport`` for reactor tests (sdk and example).

Enough of the org API (api.md) for a reactor: ``GET /me``, ``GET /modules``,
``POST /commands`` with ``Idempotency-Key`` (a replay returns the first result
with ``replayed: true``, like the org), ``POST /queries`` and
``GET /events/stream`` (SSE, resumable with ``Last-Event-ID``).

When a stream connection finds nothing new, the fake sets ``org.idle`` (tests
pass it as the reactor's ``stop``) so ``Reactor.run`` returns.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from tgzr.orgs.connect import OrgSession, StaticToken
from tgzr.orgs.contract import Problem, ProblemCode, ProblemError, StoredEvent

ORG = "https://org.test"
TOKEN = "service-token"
ISSUER = "https://issuer.test"
SUBJECT = "reactor-client"
ACTOR = f"{ISSUER}|{SUBJECT}"

CommandHandler = Callable[[dict[str, Any]], str]  # envelope -> aggregate id (raise ProblemError to refuse)
QueryHandler = Callable[[dict[str, Any]], Any]  # params -> result


def make_event(
    position: int,
    event_type: str,
    stream_id: str = "s-1",
    data: dict[str, Any] | None = None,
    *,
    actor: str = "https://issuer.test|alice",
    event_id: str | None = None,
    traceparent: str | None = None,
) -> StoredEvent:
    stream_type, _, _ = event_type.rpartition(".")
    return StoredEvent(
        position=position,
        event_id=event_id or f"ev-{position}",
        stream_type=stream_type,
        stream_id=stream_id,
        stream_version=1,
        event_type=event_type,
        schema_version=1,
        occurred_at=datetime(2026, 11, 23, 10, 0, tzinfo=UTC),
        actor=actor,
        module=event_type.split(".")[0],
        traceparent=traceparent,
        data=data or {},
    )


def _problem(code: ProblemCode, detail: str) -> httpx.Response:
    return httpx.Response(
        code.default_status, json=Problem.of(code, detail).body(), headers={"content-type": "application/problem+json"}
    )


class FakeOrg:
    def __init__(self) -> None:
        self.events: list[StoredEvent] = []
        self.head = 0  # the last position of the log
        self.stream_head: int | None = None  # where a stream without a start point begins (default: head)
        self.permissions = ["*"]
        self.event_types: list[str] = []  # what /modules says the modules emit
        self.commands: dict[str, CommandHandler] = {}
        self.queries: dict[str, QueryHandler] = {}
        self.applied: list[dict[str, Any]] = []  # commands that really ran
        self.received_keys: list[str | None] = []  # Idempotency-Key of every POST /commands
        self.idempotency: dict[str, dict[str, Any]] = {}  # key -> first result
        self.fail: dict[str, list[int | str]] = {}  # path -> statuses (or "drop") to answer first
        self.lose_response_once: set[str] = set()  # command names: apply, then fail the transport once
        self.stream_requests: list[dict[str, str | None]] = []
        self.traceparents: list[str | None] = []
        self.idle = threading.Event()
        self.position = 1000

    # -- helpers ---------------------------------------------------------------------

    def add(self, event: StoredEvent) -> StoredEvent:
        self.events.append(event)
        self.head = max(self.head, event.position)
        return event

    def session(self, token: str = TOKEN, **kw: Any) -> OrgSession:
        http = httpx.Client(transport=httpx.MockTransport(self.handle))
        return OrgSession(ORG, StaticToken(token), http=http, backoff=0.001, max_backoff=0.002, **kw)

    def applied_names(self) -> list[str]:
        return [c["command"] for c in self.applied]

    # -- the API -----------------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return _problem(ProblemCode.UNAUTHENTICATED, "invalid token")
        queued = self.fail.get(path)
        if queued:
            status = queued.pop(0)
            if status == "drop":
                raise httpx.ConnectError("connection dropped", request=request)
            return httpx.Response(int(status), json={"detail": "injected"})
        if path == "/me":
            return httpx.Response(
                200,
                json={
                    "kind": "service",
                    "issuer": ISSUER,
                    "subject": SUBJECT,
                    "app": SUBJECT,
                    "groups": [],
                    "relations": ["reactor"],
                    "permissions": self.permissions,
                },
            )
        if path == "/modules":
            return httpx.Response(
                200, json=[{"namespace": "x", "aggregates": [{"type": "x.X", "event_types": self.event_types}]}]
            )
        if path == "/commands":
            return self._command(request)
        if path == "/queries":
            body = json.loads(request.content)
            handler = self.queries.get(body["query"])
            if handler is None:
                return _problem(ProblemCode.NOT_FOUND, f"unknown query {body['query']}")
            return httpx.Response(200, json={"position": self.position, "result": handler(body.get("params", {}))})
        if path == "/events/stream":
            return self._stream(request)
        return _problem(ProblemCode.NOT_FOUND, f"no route {path}")

    def _command(self, request: httpx.Request) -> httpx.Response:
        envelope = json.loads(request.content)
        key = request.headers.get("idempotency-key")
        self.received_keys.append(key)
        self.traceparents.append(request.headers.get("traceparent"))
        if key and key in self.idempotency:  # the org's replay answer (api.md, V3-D7)
            return httpx.Response(
                200, json={**self.idempotency[key], "replayed": True}, headers={"Idempotent-Replayed": "true"}
            )
        handler = self.commands.get(envelope["command"])
        if handler is None:
            return _problem(ProblemCode.NOT_FOUND, f"unknown command {envelope['command']}")
        try:
            aggregate_id = handler(envelope)
        except ProblemError as e:
            return httpx.Response(e.status, json=e.problem.body(), headers={"content-type": "application/problem+json"})
        self.position += 1
        self.applied.append(envelope)
        result = {
            "command_id": str(uuid.uuid4()),
            "aggregate_id": aggregate_id,
            "position": self.position,
            "events": [str(uuid.uuid4())],
            "replayed": False,
        }
        if key:
            self.idempotency[key] = result
        if envelope["command"] in self.lose_response_once:
            self.lose_response_once.discard(envelope["command"])
            raise httpx.ReadError("response lost", request=request)
        return httpx.Response(200, json=result)

    def _stream(self, request: httpx.Request) -> httpx.Response:
        last = request.headers.get("last-event-id")
        after = request.url.params.get("after")
        self.stream_requests.append({"last_event_id": last, "after": after})
        types = set(request.url.params.get_list("event_types"))
        head_start = self.head if self.stream_head is None else self.stream_head
        start = int(last) if last is not None else int(after) if after is not None else head_start
        frames = [f": stream from {start}\n\n"]
        sent = 0
        for ev in sorted(self.events, key=lambda e: e.position):
            if ev.position > start and (not types or ev.event_type in types):
                frames.append(f"id: {ev.position}\nevent: {ev.event_type}\ndata: {ev.model_dump_json()}\n\n")
                sent += 1
        if self.head > start:
            frames.append(f": checkpoint {self.head}\n\n")
        if not sent:
            self.idle.set()
        return httpx.Response(200, content="".join(frames).encode(), headers={"content-type": "text/event-stream"})
