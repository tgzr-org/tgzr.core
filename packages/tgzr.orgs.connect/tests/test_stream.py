"""SSE: the frame parser and OrgSession.stream (positions, reconnects, token expiry, revocation)."""

from __future__ import annotations

import itertools

import httpx
import pytest
from cn_fakes import ORG, CountingTokens, Recorder, event_frame, problem, sse
from tgzr.orgs.connect import AccessRevoked, OrgSession, SseComment, SseEvent, StaticToken, iter_sse
from tgzr.orgs.contract import ProblemError

# -- the parser ------------------------------------------------------------------


def test_parser_events_comments_and_multiline_data():
    lines = [
        ": stream from 0",
        "id: 7",
        "event: tasks.Task.Created",
        "data: {",
        'data:  "a": 1',
        "data: }",
        "",
        ":checkpoint 9",
        "data: plain",
        "retry: 1500",
        "unknown: ignored",
        "",
        "id: 10",  # an id alone is not dispatched
        "",
        "event: half",  # cut before its empty line: dropped
    ]
    assert list(iter_sse(lines)) == [
        SseComment("stream from 0"),
        SseEvent(event="tasks.Task.Created", data='{\n "a": 1\n}', id="7"),
        SseComment("checkpoint 9"),
        SseEvent(event="message", data="plain", retry=1500),
    ]


def test_parser_field_without_colon_and_crlf():
    assert list(iter_sse(["data\r", "event:x\r", "\r"])) == [SseEvent(event="x", data="")]


def test_parser_works_on_httpx_lines():
    body = event_frame(3).replace("\n", "\r\n") + ": checkpoint 4\r\n\r\n"
    frames = list(iter_sse(httpx.Response(200, text=body).iter_lines()))
    assert isinstance(frames[0], SseEvent) and frames[0].id == "3" and '"position": 3' in frames[0].data
    assert frames[1] == SseComment("checkpoint 4")


# -- the stream -------------------------------------------------------------------


def scripted(*responses: httpx.Response):
    """Answer each connection with the next response; fail the test on an extra one."""
    queue = list(responses)

    def respond(req: httpx.Request, i: int) -> httpx.Response:
        if i < len(queue):
            return queue[i]
        return problem("not_found", 404, f"unexpected connection #{i + 1}")

    return Recorder(respond)


def stream_of(rec: Recorder, tokens=None, **kw):
    session = OrgSession(ORG, tokens or StaticToken("tok"), rec.client())
    return session.stream(reconnect_delay=0, **kw)


def test_events_and_checkpoints_move_the_position():
    rec = scripted(sse(": stream from 4\n\n", event_frame(5), ": checkpoint 9\n\n", event_frame(10)))
    seen: list[int] = []
    stream = stream_of(rec, event_types=["tickets.Ticket.Opened"], on_checkpoint=seen.append)
    assert stream.position is None
    first = next(stream)
    assert first.position == 5 and first.event_type == "tickets.Ticket.Opened" and stream.position == 5
    assert next(stream).position == 10
    assert seen == [4, 9] and stream.position == 10  # the start position is reported too
    stream.close()
    req = rec.requests[0]
    assert req.url.path == "/events/stream"
    assert req.url.params.multi_items() == [("event_types", "tickets.Ticket.Opened")]
    assert "Last-Event-ID" not in req.headers and req.headers["Accept"] == "text/event-stream"


def test_start_points():
    rec = scripted(sse(event_frame(8)))
    with stream_of(rec, after=7) as stream:
        next(stream)
    assert rec.requests[0].url.params["after"] == "7"

    rec = scripted(sse(event_frame(8)))
    with stream_of(rec, last_event_id=7) as stream:
        assert stream.position == 7
        next(stream)
    assert rec.requests[0].headers["Last-Event-ID"] == "7" and "after" not in rec.requests[0].url.params


def test_reconnects_with_last_event_id_after_a_dropped_connection():
    rec = scripted(
        sse(event_frame(1), event_frame(2), ": checkpoint 5\n\n", drop=True),
        sse(event_frame(2), event_frame(6)),  # a server resending 2 must not duplicate it
    )
    stream = stream_of(rec, after=0)
    assert [next(stream).position for _ in range(3)] == [1, 2, 6]
    assert stream.reconnects == 1
    assert rec.requests[1].headers["Last-Event-ID"] == "5"
    assert "after" not in rec.requests[1].url.params
    stream.close()


def test_a_clean_close_also_reconnects():
    rec = scripted(sse(event_frame(1)), sse(event_frame(2)))
    stream = stream_of(rec, after=0)
    assert [e.position for e in itertools.islice(stream, 2)] == [1, 2]
    assert rec.requests[1].headers["Last-Event-ID"] == "1"
    stream.close()


def test_a_drop_before_any_event_resumes_from_the_announced_start():
    rec = scripted(sse(": stream from 41\n\n", drop=True), sse(event_frame(42)))
    stream = stream_of(rec)
    assert next(stream).position == 42
    assert rec.requests[1].headers["Last-Event-ID"] == "41"
    stream.close()


def test_network_error_on_connect_is_retried():
    calls = []

    def respond(req: httpx.Request, i: int) -> httpx.Response:
        calls.append(i)
        if i == 0:
            raise httpx.ConnectError("refused", request=req)
        return sse(event_frame(3))

    stream = stream_of(Recorder(respond), after=2)
    assert next(stream).position == 3 and calls == [0, 1]
    stream.close()


def test_token_expired_refreshes_and_reconnects():
    tokens = CountingTokens()
    rec = scripted(
        sse(event_frame(1), "event: tgzr.token_expired\ndata: {}\n\n", event_frame(99)),
        sse(event_frame(2)),
    )
    stream = stream_of(rec, tokens, after=0)
    assert [next(stream).position for _ in range(2)] == [1, 2]  # 99 came after the expiry: never read
    assert tokens.invalidations == 1
    assert rec.requests[0].headers["Authorization"] == "Bearer token-1"
    assert rec.requests[1].headers["Authorization"] == "Bearer token-2"
    assert rec.requests[1].headers["Last-Event-ID"] == "1"
    stream.close()


def test_401_on_connect_refreshes_once():
    tokens = CountingTokens()
    rec = scripted(problem("unauthenticated", 401, "expired"), sse(event_frame(1)))
    stream = stream_of(rec, tokens, after=0)
    assert next(stream).position == 1 and tokens.invalidations == 1
    stream.close()

    rec = scripted(problem("unauthenticated", 401, "expired"), problem("unauthenticated", 401, "still"))
    with pytest.raises(ProblemError) as err:
        next(stream_of(rec, CountingTokens(), after=0))
    assert err.value.code == "unauthenticated"


def test_access_revoked_raises():
    rec = scripted(sse(event_frame(4), ": checkpoint 6\n\n", "event: tgzr.access_revoked\ndata: {}\n\n"))
    stream = stream_of(rec, after=0)
    assert next(stream).position == 4
    with pytest.raises(AccessRevoked) as err:
        next(stream)
    assert err.value.position == 6 and "subscribe again" in str(err.value)
    assert len(rec.requests) == 1


def test_other_errors_raise_problem_error():
    rec = scripted(problem("validation", 422, "Last-Event-ID must be a log position"))
    with pytest.raises(ProblemError) as err:
        next(stream_of(rec, last_event_id=1))
    assert err.value.code == "validation"


def test_a_lagging_org_is_retried():
    rec = scripted(problem("rate_limited", 429, "slow down"), sse(event_frame(1)))
    stream = stream_of(rec, after=0)
    assert next(stream).position == 1
    stream.close()


def test_close_ends_the_iteration():
    rec = scripted(sse(event_frame(1), event_frame(2)))
    stream = stream_of(rec, after=0)
    next(stream)
    stream.close()
    assert stream.closed
    with pytest.raises(StopIteration):
        next(stream)


def test_close_from_another_thread_wakes_a_blocked_read():
    """A reader blocked on a silent connection (the org sends keep-alives only every
    15 s) stops at once when another thread closes the stream (a reactor's stop)."""
    import socket
    import threading
    import time

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    accepted: list[socket.socket] = []

    def serve() -> None:
        conn, _ = server.accept()
        accepted.append(conn)
        conn.recv(65536)
        conn.sendall(
            b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
            + b"%x\r\n%s\r\n" % (len(event_frame(1)), event_frame(1).encode())
        )
        # then silence: no keep-alive, the connection stays open

    threading.Thread(target=serve, daemon=True).start()
    session = OrgSession(f"http://127.0.0.1:{port}", StaticToken("t"))
    stream = session.stream(after=0, read_timeout=60)
    seen: list[int] = []
    ended = threading.Event()

    def read() -> None:
        for event in stream:
            seen.append(event.position)
        ended.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = time.monotonic() + 5
    while not seen and time.monotonic() < deadline:
        time.sleep(0.01)
    assert seen == [1]
    time.sleep(0.2)  # the reader is now blocked on the silent socket
    started = time.monotonic()
    stream.close()
    assert ended.wait(2), "close() did not wake the blocked reader"
    assert time.monotonic() - started < 2
    session.close()
    for conn in accepted:
        conn.close()
    server.close()
