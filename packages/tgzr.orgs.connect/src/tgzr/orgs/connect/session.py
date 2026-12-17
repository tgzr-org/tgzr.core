"""``OrgSession``: the generic client of the org API (api.md, V3-D9..D11).

::

    from acme_tickets import contract                      # a module's contract package
    session = OrgSession("https://org.acme.example", ClientCredentials.for_org(url, cid, secret))
    result = session.command(contract.open_ticket, contract.OpenTicket(subject="Fix the build"),
                             idempotency_key=idempotency_key_for("mail", message_id))
    rows = session.query(contract.open_tickets, contract.TicketFilter())   # -> list[TicketRow]
    for event in session.stream(event_types=["tickets.Ticket.Opened"]):
        ...

Rules it applies for you:

- every error answer is raised as :class:`~tgzr.orgs.contract.ProblemError`
  (the org answers ``application/problem+json``);
- a 401 invalidates the token once and retries with a new one;
- network errors (and 429/503 answers) are retried with backoff only when the
  request is safe to repeat: queries and reads always, a command only when it
  carries an ``Idempotency-Key`` (api.md);
- the current OpenTelemetry trace context, if any, goes in ``traceparent``.
"""

from __future__ import annotations

import hashlib
import json
import random
import socket
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast, overload

import httpx
from pydantic import BaseModel, ValidationError
from tgzr.orgs.contract import (
    IDEMPOTENCY_KEY_HEADER,
    IDEMPOTENT_REPLAYED_HEADER,
    LAST_EVENT_ID_HEADER,
    PROBLEM_MEDIA_TYPE,
    CommandEnvelope,
    CommandRef,
    CommandResult,
    Problem,
    ProblemCode,
    ProblemError,
    QueryEnvelope,
    QueryRef,
    StoredEvent,
)

from ._trace import inject_trace_context
from ._version import __version__
from .sse import SseComment, SseEvent, iter_sse
from .tokens import TokenSource

__all__ = [
    "TOKEN_EXPIRED_EVENT",
    "ACCESS_REVOKED_EVENT",
    "AccessRevoked",
    "EventStream",
    "LiveStream",
    "OrgSession",
    "QueryResult",
    "idempotency_key_for",
]

P = TypeVar("P", bound=BaseModel)
R = TypeVar("R")

TOKEN_EXPIRED_EVENT = "tgzr.token_expired"
"""SSE event the org sends before closing a stream whose token expired."""
ACCESS_REVOKED_EVENT = "tgzr.access_revoked"
"""SSE event the org sends before closing a stream whose principal lost access."""

_RETRY_STATUSES = frozenset({429, 502, 503, 504})


def idempotency_key_for(*parts: object) -> str:
    """A deterministic ``Idempotency-Key`` derived from what caused a call.

    Pass the cause, for example ``idempotency_key_for("thumbnailer", event.event_id)``
    or ``idempotency_key_for(reactor_name, event.event_id, "assign")``: the same
    parts give the same key, so a retried or re-delivered reaction is replayed by
    the org instead of running twice. The parts are ``str()``-ed and hashed
    (SHA-256, 64 hex characters), so the key reveals nothing about them.
    """
    if not parts:
        raise ValueError("idempotency_key_for() needs at least one part (what caused the call)")
    encoded = json.dumps([str(p) for p in parts], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class QueryResult(Generic[R]):
    """A query answer: the projection ``position`` it reflects, and the ``result``."""

    position: int
    result: R


class AccessRevoked(Exception):
    """The org closed a subscription because the principal lost access (a member
    suspended or removed, a service removed). Reconnecting would not help.

    ``position`` is the last position the stream reached: subscribe again from
    there once access is restored."""

    def __init__(self, org_url: str, position: int | None) -> None:
        self.org_url = org_url
        self.position = position
        where = f" at position {position}" if position is not None else ""
        super().__init__(
            f"{org_url} revoked this principal's access during the subscription{where}; "
            "ask an org admin to restore it, then subscribe again from that position"
        )


def _problem_from(response: httpx.Response, method: str) -> Problem:
    """The problem document of an error ``response`` (a generic one if it sent none)."""
    body: Any = None
    try:
        body = response.json()
    except ValueError:
        pass
    ctype = response.headers.get("content-type", "")
    if isinstance(body, dict) and (PROBLEM_MEDIA_TYPE in ctype or "type" in body):
        try:
            return Problem.model_validate({"status": response.status_code, **body})
        except ValidationError:
            pass
    detail = ""
    if isinstance(body, dict) and "detail" in body:
        raw: Any = cast(dict[str, Any], body)["detail"]  # FastAPI's default error body
        detail = raw if isinstance(raw, str) else json.dumps(raw)
    if not detail:
        text = response.text.strip()
        detail = f"{method} {response.request.url} answered HTTP {response.status_code}" + (
            f": {text[:300]}" if text else ""
        )
    code: ProblemCode | None = {
        401: ProblemCode.UNAUTHENTICATED,
        403: ProblemCode.PERMISSION_DENIED,
        404: ProblemCode.NOT_FOUND,
        413: ProblemCode.PAYLOAD_TOO_LARGE,
        422: ProblemCode.VALIDATION,
        429: ProblemCode.RATE_LIMITED,
    }.get(response.status_code)
    if code is not None:
        return Problem.of(code, detail).model_copy(update={"status": response.status_code})
    return Problem(title=response.reason_phrase, status=response.status_code, detail=detail)


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after", "")
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _payload_dict(payload: BaseModel | Mapping[str, Any] | None) -> dict[str, Any]:
    if payload is None:
        return {}
    if isinstance(payload, BaseModel):
        return payload.model_dump(mode="json")
    return dict(payload)


def _filters(
    event_types: list[str] | None,
    stream_types: list[str] | None,
    stream_ids: list[str] | None,
    access_objects: list[str] | None,
) -> list[tuple[str, str]]:
    """Repeated query parameters (``?event_types=a&event_types=b``)."""
    params: list[tuple[str, str]] = []
    for name, values in (
        ("event_types", event_types),
        ("stream_types", stream_types),
        ("stream_ids", stream_ids),
        ("access_objects", access_objects),
    ):
        params.extend((name, v) for v in values or [])
    return params


class OrgSession:
    """A client of one org's API, authenticated by a :class:`TokenSource`.

    ``http``: an ``httpx.Client`` to use (tests pass one with a
    ``MockTransport``); the session creates and owns one otherwise.
    ``retries``: how many times a request that is safe to repeat is retried
    after a network error or a 429/503 answer, waiting ``backoff * 2**n``
    seconds (at most ``max_backoff``, or the answer's ``Retry-After``).

    Thread-safe: share one session between threads.
    """

    def __init__(
        self,
        org_url: str,
        tokens: TokenSource,
        http: httpx.Client | None = None,
        *,
        timeout: float = 30.0,
        retries: int = 3,
        backoff: float = 0.5,
        max_backoff: float = 10.0,
    ) -> None:
        self.org_url = org_url.rstrip("/")
        self.tokens = tokens
        self._own_http = http is None
        self.http = http if http is not None else httpx.Client(timeout=timeout)
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff = backoff
        self.max_backoff = max_backoff
        self.user_agent = f"tgzr.orgs.connect/{__version__}"

    # -- lifecycle -------------------------------------------------------------

    def close(self) -> None:
        """Close the HTTP client if the session created it."""
        if self._own_http:
            self.http.close()

    def __enter__(self) -> OrgSession:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"OrgSession({self.org_url!r}, tokens={self.tokens!r})"

    # -- the request core --------------------------------------------------------

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.tokens.access_token()}",
            "Accept": f"application/json, {PROBLEM_MEDIA_TYPE}",
            "User-Agent": self.user_agent,
        }
        if extra:
            headers.update(extra)
        inject_trace_context(headers)
        return headers

    def _delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        hint = _retry_after(response) if response is not None else None
        if hint is not None:
            return min(hint, self.max_backoff)
        return min(self.backoff * (2**attempt), self.max_backoff)

    def settings(self, ref: Any, entity_id: str | None = None) -> Any:
        """A settings key's effective values for an entity (``None``: the org root), as
        the key's model (V3-D49): ``session.settings(project, shot_id).fps``."""
        return ref.validate(self.settings_explain(ref, entity_id).values)

    def settings_explain(self, ref: Any, entity_id: str | None = None) -> Any:
        """The whole ``settings.effective`` answer: ``values``, ``sources`` (the level
        of each field set somewhere) and ``ignored``."""
        from tgzr.orgs.contract.builtins import settings as contract

        return self.query(contract.effective_settings, {"entity_id": entity_id, "key": ref.name})

    def reactor_heartbeat(self, name: str, position: int, version: str = "") -> None:
        """A declared reactor's heartbeat (``POST /admin/reactors/{name}/heartbeat``):
        the last handled position and the version running. Its own service only."""
        self._request(
            "POST",
            f"/admin/reactors/{name}/heartbeat",
            safe_to_retry=True,
            json_body={"position": int(position), "version": version},
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        safe_to_retry: bool,
        json_body: Any = None,
        params: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send one API request with the session's auth, retry and error rules."""
        url = f"{self.org_url}{path}"
        attempt = 0
        reauthenticated = False
        while True:
            try:
                response = self.http.request(method, url, json=json_body, params=params, headers=self._headers(headers))
            except httpx.TransportError as e:
                if safe_to_retry and attempt < self.retries:
                    time.sleep(self._delay(attempt))
                    attempt += 1
                    continue
                if not safe_to_retry:
                    _add_note(
                        e,
                        f"{method} {url} was not retried: a command is retried only with an idempotency_key "
                        "(it may have run; retry it yourself with a key if it must not run twice)",
                    )
                else:
                    _add_note(e, f"{method} {url} failed after {attempt + 1} attempts; is the org reachable?")
                raise
            if response.status_code == 401 and not reauthenticated:
                # The token expired or was rotated: one fresh token, one retry.
                self.tokens.invalidate()
                reauthenticated = True
                continue
            if response.status_code in _RETRY_STATUSES and safe_to_retry and attempt < self.retries:
                time.sleep(self._delay(attempt, response))
                attempt += 1
                continue
            if response.is_success:
                return response
            raise ProblemError(_problem_from(response, method))

    # -- commands and queries -------------------------------------------------------

    @overload
    def command(
        self,
        ref: CommandRef[P],
        payload: P | Mapping[str, Any],
        *,
        aggregate_id: str | None = None,
        expected_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> CommandResult: ...

    @overload
    def command(
        self,
        ref: str,
        payload: BaseModel | Mapping[str, Any] | None = None,
        *,
        aggregate_id: str | None = None,
        expected_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> CommandResult: ...

    def command(
        self,
        ref: CommandRef[Any] | str,
        payload: BaseModel | Mapping[str, Any] | None = None,
        *,
        aggregate_id: str | None = None,
        expected_version: int | None = None,
        idempotency_key: str | None = None,
    ) -> CommandResult:
        """Run one command (``POST /commands``).

        With a :class:`CommandRef`, the payload is validated by its model before
        anything is sent. ``idempotency_key`` makes the call safe to retry: the
        session then retries network errors, and the org replays the first
        result (``result.replayed``) instead of running the command twice. Use
        :func:`idempotency_key_for` to derive one from what caused the call.
        """
        if isinstance(ref, CommandRef):
            envelope = ref.envelope(payload if payload is not None else {}, aggregate_id, expected_version)
        else:
            envelope = CommandEnvelope(
                command=ref,
                aggregate_id=aggregate_id,
                expected_version=expected_version,
                payload=_payload_dict(payload),
            )
        headers = {IDEMPOTENCY_KEY_HEADER: idempotency_key} if idempotency_key else None
        response = self._request(
            "POST",
            "/commands",
            safe_to_retry=bool(idempotency_key),
            json_body=envelope.model_dump(mode="json", exclude_none=True),
            headers=headers,
        )
        result = CommandResult.model_validate(response.json())
        if response.headers.get(IDEMPOTENT_REPLAYED_HEADER, "").lower() == "true" and not result.replayed:
            result = result.model_copy(update={"replayed": True})
        return result

    def _query(
        self,
        ref: QueryRef[Any, Any] | str,
        params: BaseModel | Mapping[str, Any] | None,
        min_position: int | None,
    ) -> tuple[int, Any]:
        if isinstance(ref, QueryRef):
            envelope = ref.envelope(params if params is not None else {}, min_position)
        else:
            envelope = QueryEnvelope(query=ref, params=_payload_dict(params), min_position=min_position)
        response = self._request(
            "POST", "/queries", safe_to_retry=True, json_body=envelope.model_dump(mode="json", exclude_none=True)
        )
        body: dict[str, Any] = response.json()
        raw = body.get("result")
        result = ref.parse_result(raw) if isinstance(ref, QueryRef) else raw
        return int(body.get("position", 0)), result

    @overload
    def query(
        self, ref: QueryRef[P, R], params: P | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> R: ...

    @overload
    def query(
        self, ref: str, params: BaseModel | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> Any: ...

    def query(
        self,
        ref: QueryRef[Any, Any] | str,
        params: BaseModel | Mapping[str, Any] | None = None,
        *,
        min_position: int | None = None,
    ) -> Any:
        """Run one query (``POST /queries``) and return its result.

        With a :class:`QueryRef`, params are validated by its params model and
        the result is parsed into its result type; with a name, the raw JSON
        result is returned. ``min_position`` (for example a command result's
        ``position``) makes the org wait for the query's projections to reach it
        (read your writes); a ``projection_lagging`` answer is retried.
        """
        return self._query(ref, params, min_position)[1]

    @overload
    def query_response(
        self, ref: QueryRef[P, R], params: P | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> QueryResult[R]: ...

    @overload
    def query_response(
        self, ref: str, params: BaseModel | Mapping[str, Any] | None = None, *, min_position: int | None = None
    ) -> QueryResult[Any]: ...

    def query_response(
        self,
        ref: QueryRef[Any, Any] | str,
        params: BaseModel | Mapping[str, Any] | None = None,
        *,
        min_position: int | None = None,
    ) -> QueryResult[Any]:
        """Like :meth:`query`, with the projection position the result reflects."""
        position, result = self._query(ref, params, min_position)
        return QueryResult(position=position, result=result)

    # -- reads -------------------------------------------------------------------

    def page(self, namespace: str, name: str, params: Mapping[str, str] | None = None) -> dict[str, Any]:
        """A module page (``GET /pages/{ns}/{name}``): a remote_ui document."""
        return self._request("GET", f"/pages/{namespace}/{name}", safe_to_retry=True, params=params).json()

    def info(self) -> dict[str, Any]:
        """``GET /info``: org name and id, auth settings, API versions."""
        return self._request("GET", "/info", safe_to_retry=True).json()

    def me(self) -> dict[str, Any]:
        """``GET /me``: the principal this session's tokens belong to."""
        return self._request("GET", "/me", safe_to_retry=True).json()

    def events(
        self,
        after: int = 0,
        limit: int = 100,
        *,
        event_types: list[str] | None = None,
        stream_types: list[str] | None = None,
        stream_ids: list[str] | None = None,
        access_objects: list[str] | None = None,
    ) -> list[StoredEvent]:
        """One page of the log after ``after`` (``GET /events``): at most ``limit``
        events this principal may read, matching the filters, in position order."""
        params = [("after", str(after)), ("limit", str(limit))]
        params += _filters(event_types, stream_types, stream_ids, access_objects)
        rows: list[Any] = self._request("GET", "/events", safe_to_retry=True, params=params).json()
        return [StoredEvent.model_validate(row) for row in rows]

    def stream(
        self,
        after: int | None = None,
        *,
        last_event_id: int | str | None = None,
        event_types: list[str] | None = None,
        stream_types: list[str] | None = None,
        stream_ids: list[str] | None = None,
        access_objects: list[str] | None = None,
        on_checkpoint: Callable[[int], Any] | None = None,
        reconnect_delay: float = 0.5,
        max_reconnect_delay: float = 30.0,
        read_timeout: float = 60.0,
    ) -> EventStream:
        """Follow the log live (``GET /events/stream``, SSE); see :class:`EventStream`.

        Start points: ``last_event_id`` resumes after that position (a saved
        checkpoint); ``after`` is the same for a first connection; with neither
        the stream starts at the org's current head (new events only).
        """
        return EventStream(
            self,
            after=after,
            last_event_id=last_event_id,
            filters=_filters(event_types, stream_types, stream_ids, access_objects),
            on_checkpoint=on_checkpoint,
            reconnect_delay=reconnect_delay,
            max_reconnect_delay=max_reconnect_delay,
            read_timeout=read_timeout,
        )

    # -- blobs (V3-D79) ---------------------------------------------------------------------

    def put_blob(
        self, data: bytes, content_type: str, *, purpose: str | None = None, obj: str | None = None
    ) -> dict[str, Any]:
        """Upload bytes (``POST /blobs``); returns ``{"sha256", "size", "content_type"}``. With
        ``purpose`` and ``obj`` the org checks the purpose's write permission on ``obj`` and links
        the blob there (V3-D79); without, the upload needs ``org:blobs:write``."""
        if (purpose is None) != (obj is None):
            raise ValueError("put_blob: give both purpose and obj, or neither")
        params = {"for": f"{purpose}@{obj}"} if purpose is not None else None
        url = f"{self.org_url}/blobs"
        r = self.http.post(url, content=data, params=params, headers=self._headers({"Content-Type": content_type}))
        if r.status_code == 401:
            self.tokens.invalidate()
            r = self.http.post(url, content=data, params=params, headers=self._headers({"Content-Type": content_type}))
        if not r.is_success:
            raise ProblemError(_problem_from(r, "POST"))
        return dict(r.json())

    def get_blob(self, sha256: str) -> bytes:
        """Download a blob's bytes (``GET /blobs/{sha256}``)."""
        return self._request("GET", f"/blobs/{sha256}", safe_to_retry=True).content

    # -- the live channel (V3-D77) -----------------------------------------------------------

    def live_stream(self, topics: list[tuple[str, str]], *, read_timeout: float = 60.0) -> LiveStream:
        """Follow live topics (``GET /live/stream``): each item is a signal ``{"topic", "object",
        "sender", "data", "ts"}``. Nothing is replayed: after a reconnect only new signals come."""
        return LiveStream(self, topics, read_timeout=read_timeout)

    def live_publish(self, topic: str, obj: str, data: Mapping[str, Any] | None = None) -> None:
        """Send a signal on ``topic`` about ``obj`` (``POST /live/publish``); nothing is stored."""
        self._request(
            "POST",
            "/live/publish",
            safe_to_retry=False,
            json_body={"topic": topic, "object": obj, "data": dict(data or {})},
        )

    def live_presence(self) -> dict[str, str]:
        """The members seen now -> ``online`` or ``focused`` (``GET /live/presence``)."""
        return dict(self._request("GET", "/live/presence", safe_to_retry=True).json()["members"])

    def live_set_presence(self, mode: str, until: float | None = None) -> None:
        """Set the caller's presence mode: ``online``, or ``focused`` / ``hidden`` until a Unix
        timestamp (``POST /live/presence``)."""
        self._request("POST", "/live/presence", json_body={"mode": mode, "until": until}, safe_to_retry=True)


def _shutdown_socket(response: httpx.Response) -> None:
    """Wake a reader blocked on ``response`` in another thread. Closing the response
    alone does not: the read returns only when the server sends something (its
    keep-alive checkpoint, every 15 s), so ``close()`` took up to that long."""
    stream = response.extensions.get("network_stream")
    get_extra_info = getattr(stream, "get_extra_info", None)
    sock = get_extra_info("socket") if get_extra_info is not None else None
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed


class EventStream(Iterator[StoredEvent]):
    """A live, resumable subscription: iterate it to get :class:`StoredEvent` in order.

    - ``position`` is the last position the stream reached: the last event's,
      or a later checkpoint past events this principal may not see (or that
      the filters exclude). Save it to resume later with ``last_event_id=``.
    - ``on_checkpoint(position)`` is called (in the iterating thread) when the
      position moves without an event being yielded, after every event before it.
    - On a dropped connection or network error it reconnects with
      ``Last-Event-ID: <position>`` and backoff, so nothing is missed or repeated.
    - On ``401`` or the org's ``tgzr.token_expired`` event it invalidates the
      token and reconnects at once with a fresh one.
    - On ``tgzr.access_revoked`` it raises :class:`AccessRevoked`. Other error
      answers (403, 404, 422...) raise :class:`ProblemError`.
    - :meth:`close` (from any thread) ends the iteration; so does leaving a
      ``with`` block or breaking out of the loop.
    """

    def __init__(
        self,
        session: OrgSession,
        *,
        after: int | None,
        last_event_id: int | str | None,
        filters: list[tuple[str, str]],
        on_checkpoint: Callable[[int], Any] | None,
        reconnect_delay: float,
        max_reconnect_delay: float,
        read_timeout: float,
    ) -> None:
        self.session = session
        self.position: int | None = int(last_event_id) if last_event_id is not None else None
        self._after = after if last_event_id is None else None
        self.filters = filters
        self.on_checkpoint = on_checkpoint
        self.reconnect_delay = reconnect_delay
        self.max_reconnect_delay = max_reconnect_delay
        self.read_timeout = read_timeout
        self.reconnects = 0
        """How many times the stream reconnected (for logs and tests)."""
        self._closed = threading.Event()
        self._response: httpx.Response | None = None
        self._frames: Generator[StoredEvent, None, None] = self._run()

    # -- Iterator ----------------------------------------------------------------

    def __iter__(self) -> EventStream:
        return self

    def __next__(self) -> StoredEvent:
        return next(self._frames)

    def close(self) -> None:
        """Stop the stream (safe from another thread: it closes the connection)."""
        self._closed.set()
        response = self._response
        if response is not None:
            _shutdown_socket(response)
            try:
                response.close()
            except Exception:  # noqa: BLE001 - closing from another thread may race the reader
                pass
        try:
            self._frames.close()
        except ValueError:
            pass  # the generator is running in another thread: it sees the closed flag and stops

    def __enter__(self) -> EventStream:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    # -- internals -------------------------------------------------------------------

    def _advance(self, position: int) -> None:
        """A checkpoint: the stream moved to ``position`` without an event."""
        if self.position is None or position > self.position:
            self.position = position
            if self.on_checkpoint is not None:
                self.on_checkpoint(position)

    def _connect_params(self) -> tuple[list[tuple[str, str]], dict[str, str]]:
        params = list(self.filters)
        headers = {"Accept": "text/event-stream", "Cache-Control": "no-store"}
        if self.position is not None:
            headers[LAST_EVENT_ID_HEADER] = str(self.position)
        elif self._after is not None:
            params.append(("after", str(self._after)))
        return params, headers

    def _sleep(self, delay: float) -> None:
        if delay > 0:
            self._closed.wait(delay * random.uniform(0.5, 1.0))

    def _run(self) -> Generator[StoredEvent, None, None]:
        s = self.session
        url = f"{s.org_url}/events/stream"
        delay = self.reconnect_delay
        refused_tokens = 0  # consecutive 401s: a second one in a row is final
        timeout = httpx.Timeout(s.timeout, read=self.read_timeout)
        while not self._closed.is_set():
            params, extra = self._connect_params()
            reconnect_now = False
            try:
                with s.http.stream("GET", url, params=tuple(params), headers=s._headers(extra), timeout=timeout) as r:  # pyright: ignore[reportPrivateUsage]
                    self._response = r
                    if r.status_code == 401:
                        r.read()
                        refused_tokens += 1
                        if refused_tokens > 1:
                            raise ProblemError(_problem_from(r, "GET"))
                        s.tokens.invalidate()
                        continue
                    if not r.is_success:
                        r.read()
                        if r.status_code in _RETRY_STATUSES:
                            self._sleep(_retry_after(r) or delay)
                            delay = min(max(delay, 0.1) * 2, self.max_reconnect_delay)
                            continue
                        raise ProblemError(_problem_from(r, "GET"))
                    refused_tokens = 0
                    for frame in iter_sse(r.iter_lines()):
                        if self._closed.is_set():
                            return
                        if isinstance(frame, SseComment):
                            self._on_comment(frame.text)
                            continue
                        if frame.event == TOKEN_EXPIRED_EVENT:
                            s.tokens.invalidate()
                            reconnect_now = True
                            break
                        if frame.event == ACCESS_REVOKED_EVENT:
                            raise AccessRevoked(s.org_url, self.position)
                        event = self._event_of(frame)
                        if event is None:
                            continue
                        delay = self.reconnect_delay  # the connection works: reset the backoff
                        yield event
            except (httpx.TransportError, httpx.StreamError):
                if self._closed.is_set():
                    return
            finally:
                self._response = None
            if self._closed.is_set():
                return
            self.reconnects += 1
            if not reconnect_now:
                self._sleep(delay)
                delay = min(max(delay, 0.1) * 2, self.max_reconnect_delay)

    def _on_comment(self, text: str) -> None:
        word, _, rest = text.partition(" ")
        if word == "checkpoint":
            try:
                self._advance(int(rest))
            except ValueError:
                pass
        elif text.startswith("stream from ") and self.position is None:
            # The org says where a stream that started at its head begins: if the
            # connection drops before any event, the reconnect resumes from there.
            try:
                self._advance(int(text.removeprefix("stream from ")))  # reported like a checkpoint
            except ValueError:
                pass

    def _event_of(self, frame: SseEvent) -> StoredEvent | None:
        if not frame.data:
            return None
        event = StoredEvent.model_validate_json(frame.data)
        position = event.position
        if frame.id is not None:
            try:
                position = int(frame.id)
            except ValueError:
                pass
        if self.position is not None and position <= self.position:
            return None  # already delivered (a server resending after a reconnect)
        self.position = position
        return event


class LiveStream(Iterator[dict[str, Any]]):
    """Live signals (V3-D77): iterate it to get each signal as a dict. Reconnects with backoff
    on network errors and at once on ``401``/``tgzr.token_expired``; raises
    :class:`AccessRevoked` on ``tgzr.access_revoked``. :meth:`close` (any thread) ends it.
    ``connected`` is True once the org opened the stream."""

    def __init__(self, session: OrgSession, topics: list[tuple[str, str]], *, read_timeout: float = 60.0) -> None:
        self.session = session
        self.topics = list(topics)
        self.read_timeout = read_timeout
        self.connected = False
        self.reconnects = 0
        self._closed = threading.Event()
        self._response: httpx.Response | None = None
        self._frames: Generator[dict[str, Any], None, None] = self._run()

    def __iter__(self) -> LiveStream:
        return self

    def __next__(self) -> dict[str, Any]:
        return next(self._frames)

    def close(self) -> None:
        self._closed.set()
        response = self._response
        if response is not None:
            _shutdown_socket(response)
            try:
                response.close()
            except Exception:  # noqa: BLE001 - closing from another thread may race the reader
                pass
        try:
            self._frames.close()
        except ValueError:
            pass

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def _run(self) -> Generator[dict[str, Any], None, None]:
        s = self.session
        url = f"{s.org_url}/live/stream"
        delay = 0.5
        refused_tokens = 0
        timeout = httpx.Timeout(s.timeout, read=self.read_timeout)
        params = tuple(("topic", f"{t}@{o}") for t, o in self.topics)
        while not self._closed.is_set():
            reconnect_now = False
            try:
                headers = s._headers({"Accept": "text/event-stream", "Cache-Control": "no-store"})  # pyright: ignore[reportPrivateUsage]
                with s.http.stream("GET", url, params=params, headers=headers, timeout=timeout) as r:
                    self._response = r
                    if r.status_code == 401:
                        r.read()
                        refused_tokens += 1
                        if refused_tokens > 1:
                            raise ProblemError(_problem_from(r, "GET"))
                        s.tokens.invalidate()
                        continue
                    if not r.is_success:
                        r.read()
                        if r.status_code in _RETRY_STATUSES:
                            self._closed.wait(_retry_after(r) or delay)
                            delay = min(delay * 2, 30.0)
                            continue
                        raise ProblemError(_problem_from(r, "GET"))
                    refused_tokens = 0
                    self.connected = True
                    for frame in iter_sse(r.iter_lines()):
                        if self._closed.is_set():
                            return
                        if isinstance(frame, SseComment):
                            continue
                        if frame.event == TOKEN_EXPIRED_EVENT:
                            s.tokens.invalidate()
                            reconnect_now = True
                            break
                        if frame.event == ACCESS_REVOKED_EVENT:
                            raise AccessRevoked(s.org_url, None)
                        if frame.data:
                            delay = 0.5
                            yield json.loads(frame.data)
            except (httpx.TransportError, httpx.StreamError):
                if self._closed.is_set():
                    return
            finally:
                self._response = None
                self.connected = False
            if self._closed.is_set():
                return
            self.reconnects += 1
            if not reconnect_now:
                self._closed.wait(delay * random.uniform(0.5, 1.0))
                delay = min(delay * 2, 30.0)


def _add_note(error: BaseException, note: str) -> None:
    """``error.add_note(note)``; on Python 3.10 (an app's embedded Python), which has no notes,
    the note is kept in ``__notes__`` and appended to the message, so it is still shown."""
    if sys.version_info >= (3, 11):
        error.add_note(note)
        return
    error.__notes__ = [*getattr(error, "__notes__", []), note]  # type: ignore[attr-defined]
    if error.args and isinstance(error.args[0], str):
        error.args = (f"{error.args[0]}\n{note}", *error.args[1:])
