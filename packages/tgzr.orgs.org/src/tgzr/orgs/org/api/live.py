"""``/live``: the live channel (V3-D77, :mod:`tgzr.orgs.org.live`).

- ``GET /live/stream?topic=talky.typing@entity:42&topic=org.presence@org:self``:
  Server-Sent Events, one ``event: <topic>`` frame per signal. No ids and no
  resume: a reconnecting client only gets what is said from then on.
- ``POST /live/publish`` ``{"topic", "object", "data"}``: fire and forget (202).
- ``GET /live/presence``: the members online now.

Each topic's permission is checked on the object when subscribing and when
publishing (``Org.decide``); access is re-checked every 30 seconds while a stream
is open, and the stream ends when its token expires or access is lost.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

import anyio
from fastapi import FastAPI, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from tgzr.orgs.contract import ProblemCode, ProblemError
from tgzr.orgs.org.auth import AuthError, Forbidden, Principal
from tgzr.orgs.org.live import MAX_DATA_BYTES, PRESENCE_TOPIC, LiveTopic

KEEPALIVE_EVERY = 15.0
RECHECK_EVERY = 30.0


class LivePublish(BaseModel):
    topic: str = Field(description="<namespace>.<name>, a topic a module declares")
    object: str = Field(description="The access object the signal is about, e.g. entity:42")
    data: dict[str, Any] = Field(default_factory=dict)


class LivePresence(BaseModel):
    online: list[str] = Field(description="Member ids online now")


def _member_id(org: Any, p: Principal) -> str | None:
    if p.kind != "user":
        return None
    member = org.member_book.by_identity(p.issuer, p.subject)
    return member.id if member is not None else None


def _topic(org: Any, name: str) -> LiveTopic | None:
    return org.registry.live_topics.get(name)


def _may_read(org: Any, p: Principal, topic: str, obj: str) -> bool:
    if topic == PRESENCE_TOPIC:
        return obj == "org:self" and _member_id(org, p) is not None
    spec = _topic(org, topic)
    return spec is not None and bool(org.decide(p, spec.read, obj).allowed)


def _parse_keys(org: Any, values: list[str]) -> frozenset[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for v in values:
        topic, sep, obj = v.partition("@")
        if not sep or not topic or not obj:
            raise ProblemError.of(
                ProblemCode.VALIDATION, f"topic {v!r}: write <topic>@<object>, e.g. org.presence@org:self"
            )
        if topic != PRESENCE_TOPIC and _topic(org, topic) is None:
            known = ", ".join(sorted([PRESENCE_TOPIC, *org.registry.live_topics])) or PRESENCE_TOPIC
            raise ProblemError.of(ProblemCode.VALIDATION, f"unknown live topic {topic!r} (known: {known})")
        keys.add((topic, obj))
    return frozenset(keys)


def add_live_routes(app: FastAPI, org: Any, authenticate: Any) -> None:
    @app.get(
        "/live/stream",
        tags=["org"],
        operation_id="live_stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def live_stream(
        request: Request,
        principal: Annotated[Principal, authenticate],
        topic: Annotated[list[str] | None, Query()] = None,
    ) -> StreamingResponse:
        """Subscribe to live topics (SSE). Nothing is replayed."""
        keys = _parse_keys(org, topic or [])
        denied = sorted(f"{t}@{o}" for t, o in keys if not _may_read(org, principal, t, o))
        if denied:
            raise Forbidden("live", ", ".join(denied))
        token = request.headers.get("authorization", "")[7:]
        expires = float(principal.claims.get("exp", 0)) or None
        member = _member_id(org, principal)
        sub = org.live.subscribe(keys, member, asyncio.get_running_loop())

        def _lost_keys(who: Principal) -> list[tuple[str, str]]:
            return [k for k in keys if not _may_read(org, who, *k)]

        async def frames() -> AsyncIterator[str]:
            last_check = time.monotonic()
            p = principal
            try:
                yield ": live\n\n"
                while True:
                    if await request.is_disconnected() or org.stopping.is_set():
                        return
                    if expires is not None and time.time() >= expires:
                        yield "event: tgzr.token_expired\ndata: {}\n\n"
                        return
                    if token and time.monotonic() - last_check >= RECHECK_EVERY:
                        last_check = time.monotonic()
                        try:
                            p = await anyio.to_thread.run_sync(org.authenticator.authenticate, token)
                        except (AuthError, Forbidden):
                            yield "event: tgzr.access_revoked\ndata: {}\n\n"
                            return
                        lost = await anyio.to_thread.run_sync(_lost_keys, p)
                        if lost:
                            yield "event: tgzr.access_revoked\ndata: {}\n\n"
                            return
                    try:
                        msg = await asyncio.wait_for(sub.queue.get(), timeout=min(KEEPALIVE_EVERY, 1.0))
                    except TimeoutError:
                        continue
                    yield f"event: {msg['topic']}\ndata: {json.dumps(msg, separators=(',', ':'))}\n\n"
            finally:
                org.live.unsubscribe(sub)

        return StreamingResponse(
            frames(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/live/publish", tags=["org"], status_code=202, operation_id="live_publish")
    def live_publish(body: LivePublish, principal: Annotated[Principal, authenticate]) -> dict[str, str]:
        """Send a signal to the subscribers of a topic on an object; nothing is stored."""
        spec = _topic(org, body.topic)
        if spec is None or spec.publish is None:
            raise ProblemError.of(ProblemCode.VALIDATION, f"live topic {body.topic!r} does not take publishes")
        if len(json.dumps(body.data, separators=(",", ":"))) > MAX_DATA_BYTES:
            raise ProblemError.of(ProblemCode.VALIDATION, f"live data is limited to {MAX_DATA_BYTES} bytes")
        decision = org.decide(principal, spec.publish, body.object)
        if not decision.allowed:
            raise Forbidden(spec.publish, body.object)
        org.live.publish(body.topic, body.object, body.data, sender=_member_id(org, principal) or principal.actor)
        return {"status": "sent"}

    @app.get("/live/presence", tags=["org"], response_model=LivePresence, operation_id="live_presence")
    def live_presence(principal: Annotated[Principal, authenticate]) -> LivePresence:
        """Members online now (an open /live/stream, or a heartbeat within 75 seconds)."""
        if _member_id(org, principal) is None:
            raise Forbidden("live", PRESENCE_TOPIC)
        return LivePresence(online=org.live.online())
