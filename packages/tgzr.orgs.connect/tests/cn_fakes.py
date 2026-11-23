"""Shared fakes for the tgzr.orgs.connect tests (prefixed: tests/ folders share sys.path)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx

ORG = "https://org.test"
ISSUER = "https://issuer.test"


class CountingTokens:
    """A TokenSource handing out token-1, token-2... and counting invalidations."""

    def __init__(self) -> None:
        self.n = 1
        self.invalidations = 0

    def access_token(self) -> str:
        return f"token-{self.n}"

    def invalidate(self) -> None:
        self.invalidations += 1
        self.n += 1


class Recorder:
    """A MockTransport handler: records requests, answers with ``respond(request, index)``."""

    def __init__(self, respond: Callable[[httpx.Request, int], httpx.Response]) -> None:
        self.respond = respond
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request, len(self.requests) - 1)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))

    def body(self, index: int = -1) -> Any:
        return json.loads(self.requests[index].content)


def problem(code: str, status: int, detail: str, **extra: Any) -> httpx.Response:
    return httpx.Response(
        status,
        headers={"content-type": "application/problem+json"},
        json={
            "type": f"https://tgzr.net/problems/{code}",
            "title": code,
            "status": status,
            "detail": detail,
            **extra,
        },
    )


def stored_event(position: int, event_type: str = "tickets.Ticket.Opened", **data: Any) -> dict[str, Any]:
    return {
        "position": position,
        "event_id": f"ev-{position}",
        "stream_type": event_type.rpartition(".")[0],
        "stream_id": "t-1",
        "stream_version": position,
        "event_type": event_type,
        "schema_version": 1,
        "occurred_at": "2026-11-23T10:00:00Z",
        "actor": "https://issuer.test|alice",
        "module": "tickets",
        "data": data or {"n": position},
    }


def event_frame(position: int, event_type: str = "tickets.Ticket.Opened") -> str:
    data = json.dumps(stored_event(position, event_type))
    return f"id: {position}\nevent: {event_type}\ndata: {data}\n\n"


class SseBody(httpx.SyncByteStream):
    """An SSE body sent in chunks; ``drop=True`` cuts the connection at the end
    (a network error) instead of closing it cleanly."""

    def __init__(self, *chunks: str, drop: bool = False) -> None:
        self.chunks = chunks
        self.drop = drop

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            yield chunk.encode()
        if self.drop:
            raise httpx.ReadError("connection reset by peer")


def sse(*chunks: str, drop: bool = False) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=SseBody(*chunks, drop=drop))
